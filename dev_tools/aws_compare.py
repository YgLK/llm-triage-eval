from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from dev_tools import aws_pilot


@dataclass(frozen=True)
class Run:
    path: Path
    manifest: dict[str, Any]
    experiment: aws_pilot.ThreeTextExperiment
    requests: list[aws_pilot.PilotRequest]
    results: list[dict[str, Any]]
    arms: tuple[aws_pilot.Arm, ...]


def _load(run_dir: Path) -> Run:
    manifest = aws_pilot._read_manifest(run_dir)
    experiment, arms = aws_pilot._manifest_experiment_arms(manifest)
    if (
        not isinstance(experiment, aws_pilot.ThreeTextExperiment)
        or experiment.split != "test"
    ):
        raise ValueError("comparison requires three_text test runs")
    requests, results, loaded_arms = aws_pilot._load_run(run_dir)
    if loaded_arms != arms:
        raise ValueError(f"run arm contract differs: {run_dir}")
    return Run(run_dir, manifest, experiment, requests, results, arms)


def _validate_pair(baseline: Run, candidate: Run) -> None:
    if (
        baseline.manifest["schema_version"] != aws_pilot.SCHEMA_VERSION
        or candidate.manifest["schema_version"] != aws_pilot.SCHEMA_VERSION
    ):
        raise ValueError("comparison requires schema3 runs")
    if (
        baseline.experiment.tokenizer != "whitespace"
        or candidate.experiment.tokenizer != "alphanumeric_stopwords"
    ):
        raise ValueError(
            "tokenizer pair must be whitespace then alphanumeric_stopwords"
        )
    for name in ("questions", "pages", "support_inputs"):
        if (
            baseline.manifest["inputs"][name]["sha256"]
            != candidate.manifest["inputs"][name]["sha256"]
        ):
            raise ValueError(f"paired run {name} hashes differ")
    for name in (
        "run_config",
        "arms",
        "request_order",
        "top_k",
        "counts",
        "system_prompt_sha256",
        "runner_sha256",
    ):
        if baseline.manifest[name] != candidate.manifest[name]:
            raise ValueError(f"paired run {name} contracts differ")
    if baseline.experiment.questions_sha256 != candidate.experiment.questions_sha256:
        raise ValueError("paired experiment question hashes differ")
    if len(baseline.requests) != len(candidate.requests):
        raise ValueError("paired request counts differ")
    for left, right in zip(baseline.requests, candidate.requests, strict=True):
        if (left.example_id, left.arm) != (right.example_id, right.arm):
            raise ValueError("paired request order differs")
        if (
            left.question_text != right.question_text
            or left.choices != right.choices
            or left.offered_choice_ids != right.offered_choice_ids
        ):
            raise ValueError(f"paired question contract differs: {left.example_id}")
        if left.arm != "keyword_text" and left.prompt_sha256 != right.prompt_sha256:
            raise ValueError(
                f"paired control prompt differs: {left.example_id} {left.arm}"
            )


def _score_metrics(
    metrics: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any]:
    denominator = metrics["questions"]
    return {
        arm: {
            "exact_set_match": f"{values['accuracy_numerator']}/{denominator}",
            "valid_outputs": f"{values['valid_outputs']}/{denominator}",
            "valid_key_agreement": f"{values['key_agreement_among_valid_numerator']}/{values['key_agreement_among_valid_denominator']}",
            "support_page_recall": {
                "found": values["mapped_support_pages_found"],
                "total": values["mapped_support_pages_total"],
                "rate": values["mapped_support_page_recall"],
            },
            "questions_with_any_reference": sum(
                row["support_page_overlap_count"] > 0
                for row in rows
                if row["arm"] == arm
            ),
            "questions_with_all_references": sum(
                row["support_page_overlap_count"] == row["support_page_count"]
                for row in rows
                if row["arm"] == arm
            ),
            "citation_page_membership": f"{values['citation_membership_passes']}/{denominator}",
            "citation_quote_verbatim": f"{values['citation_quote_passes']}/{denominator}",
            "blank_citation_answers": f"{values['blank_citation_answers']}/{denominator}",
            "transport_failures": values["transport_failures"],
            "parse_failures": values["parse_failures"],
            "invalid_outputs": values["invalid_outputs"],
        }
        for arm, values in metrics["arms"].items()
    }


def _cost_and_latency(
    results: list[dict[str, Any]], arms: tuple[aws_pilot.Arm, ...]
) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for arm in arms:
        known: list[Decimal] = []
        latency: list[float] = []
        unknown_costs = 0
        for row in results:
            if row["arm"] != arm:
                continue
            try:
                cost = Decimal(str(row.get("provider_cost")))
                if not cost.is_finite() or cost < 0:
                    raise InvalidOperation
                known.append(cost)
            except (InvalidOperation, ValueError):
                unknown_costs += 1
            elapsed = row.get("elapsed_seconds")
            if (
                isinstance(elapsed, (int, float))
                and not isinstance(elapsed, bool)
                and math.isfinite(elapsed)
                and elapsed >= 0
            ):
                latency.append(float(elapsed))
        report[arm] = {
            "known_provider_cost_sum": str(sum(known, Decimal(0))),
            "unknown_cost_calls": unknown_costs,
            "median_elapsed_seconds": statistics.median(latency) if latency else None,
            "min_elapsed_seconds": min(latency) if latency else None,
            "max_elapsed_seconds": max(latency) if latency else None,
            "latency_observations": len(latency),
        }
    return report


def _paired_keyword(scores: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    by_run = [
        {row["example_id"]: row for row in rows if row["arm"] == "keyword_text"}
        for rows in scores.values()
    ]
    if set(by_run[0]) != set(by_run[1]):
        raise ValueError("scored keyword question IDs differ")
    candidate_wins: list[str] = []
    baseline_wins: list[str] = []
    ties: list[str] = []
    reference_changes: dict[str, list[str]] = {
        "candidate_improved": [],
        "baseline_improved": [],
        "unchanged": [],
    }
    for example_id in by_run[0]:
        baseline_match = by_run[0][example_id]["exact_set_match"]
        candidate_match = by_run[1][example_id]["exact_set_match"]
        if candidate_match and not baseline_match:
            candidate_wins.append(example_id)
        elif baseline_match and not candidate_match:
            baseline_wins.append(example_id)
        else:
            ties.append(example_id)
        left = by_run[0][example_id]["support_page_overlap_count"]
        right = by_run[1][example_id]["support_page_overlap_count"]
        change = (
            "candidate_improved"
            if right > left
            else "baseline_improved"
            if left > right
            else "unchanged"
        )
        reference_changes[change].append(example_id)
    return {
        "exact_match": {
            "denominator": len(by_run[0]),
            "candidate_wins": candidate_wins,
            "baseline_wins": baseline_wins,
            "ties": ties,
        },
        "reference_coverage": {"denominator": len(by_run[0]), **reference_changes},
    }


def _summary_markdown(summary: dict[str, Any]) -> str:
    pair = summary["paired_keyword_exact_match"]
    references = summary["paired_keyword_reference_coverage"]
    lines = [
        "# AWS retrieval comparison",
        "",
        f"Questions: {summary['questions']}",
        f"Candidate keyword wins: {len(pair['candidate_wins'])}",
        f"Baseline keyword wins: {len(pair['baseline_wins'])}",
        f"Keyword ties: {len(pair['ties'])}",
        f"Questions with improved reference coverage: {len(references['candidate_improved'])}",
        f"Questions with regressed reference coverage: {len(references['baseline_improved'])}",
        f"Questions with unchanged reference coverage: {len(references['unchanged'])}",
        "",
        "## Per-run scores",
    ]
    for label, arms in summary["arms"].items():
        lines.extend(["", f"{label}:"])
        for arm, values in arms.items():
            recall = values["support_page_recall"]
            lines.append(
                f"- {arm}: exact {values['exact_set_match']}, valid {values['valid_outputs']}, "
                f"support pages {recall['found']}/{recall['total']}, "
                f"questions with any/all references {values['questions_with_any_reference']}/{values['questions_with_all_references']}, citations "
                f"{values['citation_page_membership']} membership and "
                f"{values['citation_quote_verbatim']} verbatim quotes."
            )
    lines.extend(
        [
            "",
            "Latency is descriptive elapsed time from one run per tokenizer and includes retries.",
            "Provider cost totals include known calls; unknown call costs are counted separately.",
            "Separate runs can have provider drift. This summary makes no significance or speedup claim.",
            "",
        ]
    )
    return "\n".join(lines)


def compare_runs(
    *, baseline_run: Path, candidate_run: Path, answer_key: Path, output_dir: Path
) -> dict[str, Any]:
    if output_dir.exists():
        raise ValueError(f"comparison output directory already exists: {output_dir}")
    baseline, candidate = _load(baseline_run.resolve()), _load(candidate_run.resolve())
    _validate_pair(baseline, candidate)

    metrics = {
        "baseline": aws_pilot.score_run(baseline.path, answer_key.resolve()),
        "candidate": aws_pilot.score_run(candidate.path, answer_key.resolve()),
    }
    scores = {
        label: [
            json.loads(line)
            for line in (run.path / "scores.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        for label, run in (("baseline", baseline), ("candidate", candidate))
    }
    paired = _paired_keyword(scores)
    summary = {
        "schema_version": 1,
        "questions": metrics["baseline"]["questions"],
        "split": "test",
        "tokenizers": {
            "baseline": baseline.experiment.tokenizer,
            "candidate": candidate.experiment.tokenizer,
        },
        "input_sha256": {
            name: baseline.manifest["inputs"][name]["sha256"]
            for name in ("questions", "pages", "support_inputs")
        },
        "paired_keyword_exact_match": paired["exact_match"],
        "paired_keyword_reference_coverage": paired["reference_coverage"],
        "arms": {
            label: _score_metrics(value, scores[label])
            for label, value in metrics.items()
        },
        "provider_cost_and_latency": {
            "baseline": _cost_and_latency(baseline.results, baseline.arms),
            "candidate": _cost_and_latency(candidate.results, candidate.arms),
        },
        "latency_note": "Descriptive single-run elapsed time; includes retries.",
        "scope_note": "Separate runs can have provider drift. No significance or speedup claim.",
    }
    output_dir.mkdir(parents=True, exist_ok=False)
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "summary.md").write_text(_summary_markdown(summary), encoding="utf-8")
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Compare paired AWS retrieval runs.")
    parser.add_argument("--baseline-run", required=True)
    parser.add_argument("--candidate-run", required=True)
    parser.add_argument("--answer-key", required=True)
    parser.add_argument("--output-dir", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = compare_runs(
            baseline_run=Path(args.baseline_run),
            candidate_run=Path(args.candidate_run),
            answer_key=Path(args.answer_key),
            output_dir=Path(args.output_dir),
        )
    except Exception as exc:
        print(f"AWS comparison error: {exc}", file=sys.stderr)
        return 2
    print(
        f"Wrote paired AWS comparison for {summary['questions']} questions to "
        f"{Path(args.output_dir).resolve()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
