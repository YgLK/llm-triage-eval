from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from dev_tools import aws_compare, aws_pilot
from llm_triage_eval.config.settings import Settings
from llm_triage_eval.evaluation.metadata import file_sha256, read_git_state

_INFERENCE_BUNDLE_FILES = {
    "corpus/pages.jsonl",
    "experiment.json",
    "questions.jsonl",
    "support-inputs.jsonl",
}
_PLACEHOLDER_MODELS = {"", "unresolved", "tbd", "todo", "placeholder", "changeme"}
_INPUT_NAMES = ("pages", "questions", "support_inputs", "experiment")
_PROTOCOL_REQUIRED = (
    "experiment",
    "run_config",
    "inputs",
    "requests_sha256",
    "runner_sha256",
    "scoring_key",
)
_CONTRACT_FIELDS = (
    "schema_version",
    "experiment",
    "arms",
    "request_order",
    "requests_sha256",
    "system_prompt_sha256",
    "top_k",
    "counts",
)


def _check_bundle_files(pilot_dir: Path) -> None:
    if not pilot_dir.is_dir():
        raise ValueError(
            f"missing pilot bundle directory: {pilot_dir}; prepare it with "
            "`python -m dev_tools.aws_prepare` or restore the local course bundle"
        )
    present = {
        path.relative_to(pilot_dir).as_posix()
        for path in pilot_dir.rglob("*")
        if path.is_file()
    }
    missing = sorted(_INFERENCE_BUNDLE_FILES - present)
    if missing:
        raise ValueError(
            f"pilot bundle is missing required private artifacts in {pilot_dir}: "
            f"{missing}; restore the prepared bundle"
        )
    extra = sorted(present - _INFERENCE_BUNDLE_FILES)
    if extra:
        raise ValueError(
            f"pilot bundle contains files outside the inference contract "
            f"(keys and reviews must stay out of inference inputs): {extra}"
        )


def _request_bytes(requests: list[aws_pilot.PilotRequest]) -> bytes:
    return "".join(
        json.dumps(row.model_dump(mode="json"), ensure_ascii=False) + "\n"
        for row in requests
    ).encode()


def _diff_keys(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    return sorted(
        key for key in set(left) | set(right) if left.get(key) != right.get(key)
    )


def _read_protocol(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"frozen protocol is missing: {path}; run preflight first")
    protocol = aws_pilot._read_json(path)
    if (
        not isinstance(protocol, dict)
        or protocol.get("schema_version") != 1
        or protocol.get("kind") != "smaller_model_followup"
    ):
        raise ValueError(f"not a smaller-model follow-up protocol: {path}")
    missing = [name for name in _PROTOCOL_REQUIRED if name not in protocol]
    if missing or not isinstance(protocol["run_config"], dict):
        raise ValueError(f"invalid frozen protocol, missing {missing}: {path}")
    return protocol


def _check_scoring_key(protocol: dict[str, Any]) -> None:
    key = protocol["scoring_key"]
    path = Path(key["path"])
    if not path.is_file():
        raise ValueError(f"scoring key from frozen protocol is missing: {path}")
    if file_sha256(path) != key["sha256"]:
        raise ValueError(f"scoring key differs from frozen protocol: {path}")


def _historical_run(run_dir: Path) -> tuple[dict[str, Any], bytes]:
    manifest_path = run_dir / "manifest.json"
    requests_path = run_dir / "requests.jsonl"
    if not manifest_path.is_file() or not requests_path.is_file():
        raise ValueError(
            "historical normalized run is missing manifest.json or "
            f"requests.jsonl: {run_dir}"
        )
    manifest = aws_pilot._read_manifest(run_dir)
    experiment = manifest.get("experiment")
    if (
        not isinstance(experiment, dict)
        or experiment.get("kind") != "three_text"
        or experiment.get("split") != "test"
        or experiment.get("tokenizer") != "alphanumeric_stopwords"
    ):
        raise ValueError(
            "historical run must be the normalized test run (three_text, test "
            f"split, alphanumeric_stopwords): {run_dir}"
        )
    if file_sha256(requests_path) != manifest["requests_sha256"]:
        raise ValueError("historical requests.jsonl hash differs from its manifest")
    return manifest, requests_path.read_bytes()


def preflight(
    *,
    config_file: Path,
    pilot_dir: Path,
    historical_run: Path,
    answer_key: Path,
    output_dir: Path,
) -> dict[str, Any]:
    pilot_dir = pilot_dir.resolve()
    historical_run = historical_run.resolve()
    _check_bundle_files(pilot_dir)
    config = Settings.load(config_file).runtime
    prepared = aws_pilot._prepare_experiment(pilot_dir, config)
    slots = [(request.example_id, request.arm) for request in prepared.requests]
    if len(slots) != len(set(slots)) or len(prepared.requests) != (
        prepared.question_count * len(prepared.arms)
    ):
        raise ValueError(
            "request matrix must hold exactly one response slot per "
            "question and condition"
        )
    print(
        f"bundle verified: {prepared.question_count} unique questions x "
        f"{len(prepared.arms)} conditions = {len(prepared.requests)} requests"
    )
    history_manifest, history_requests = _historical_run(historical_run)
    for name in _INPUT_NAMES:
        recorded = history_manifest["inputs"][name]["sha256"]
        if prepared.inputs[name]["sha256"] != recorded:
            raise ValueError(f"input hash differs from the historical run: {name}")
    request_bytes = _request_bytes(prepared.requests)
    if request_bytes != history_requests:
        raise ValueError(
            "generated requests differ from the historical normalized run; "
            "prompts or context changed — refusing to freeze the protocol"
        )
    print(
        "inputs and requests verified: byte-identical to the historical run "
        f"({history_manifest['requests_sha256'][:12]}...)"
    )
    model = (config.chat_model or "").strip()
    if model.lower() in _PLACEHOLDER_MODELS:
        raise ValueError(
            f"chat_model is unresolved in {config_file}; select the deployment "
            "candidate, then re-run preflight to freeze the protocol"
        )
    history_config = history_manifest.get("run_config")
    if not isinstance(history_config, dict):
        raise ValueError("historical manifest lacks run_config")
    run_config = aws_pilot._run_config(config)
    expected_config = {**history_config, "model": model}
    if run_config != expected_config:
        raise ValueError(
            f"run settings differ from the historical run: "
            f"{_diff_keys(run_config, expected_config)}; "
            f"restore the historical values in {config_file}"
        )
    key_path = answer_key.resolve()
    if not key_path.is_file():
        raise ValueError(
            f"scoring key is missing: {key_path}; restore the frozen scoring artifact"
        )
    key_ids = {
        row.example_id for row in aws_pilot._read_jsonl(key_path, aws_pilot.AnswerKey)
    }
    if key_ids != {request.example_id for request in prepared.requests}:
        raise ValueError(
            "scoring key question IDs differ from the experiment questions"
        )
    repo_root = Path(__file__).resolve().parents[1]
    git = read_git_state(repo_root)
    protocol = {
        "schema_version": 1,
        "kind": "smaller_model_followup",
        "created_at": datetime.now(UTC).isoformat(),
        "config_file": str(Path(config_file).resolve()),
        "pilot_dir": str(pilot_dir),
        "experiment": prepared.experiment.model_dump(mode="json"),
        "run_config": run_config,
        "inputs": prepared.inputs,
        "requests_sha256": hashlib.sha256(request_bytes).hexdigest(),
        "counts": {
            "pages": prepared.page_count,
            "questions": prepared.question_count,
            "requests": len(prepared.requests),
        },
        "historical_run": {
            "path": str(historical_run),
            "model": history_manifest["run_config"].get("model"),
            "requests_sha256": history_manifest["requests_sha256"],
            "runner_sha256": history_manifest["runner_sha256"],
            "started_at": history_manifest.get("started_at"),
        },
        "scoring_key": {"path": str(key_path), "sha256": file_sha256(key_path)},
        "runner_sha256": file_sha256(Path(aws_pilot.__file__).resolve()),
        "tool_sha256": file_sha256(Path(__file__).resolve()),
        "git": {"sha": git.sha, "dirty": git.dirty},
        "checks": [
            "bundle contains only inference inputs; no keys or reviews",
            "exactly one response slot per question and condition",
            "input hashes match the historical normalized run",
            "requests byte-identical to the historical normalized run",
            "inference settings match the historical run except the model",
        ],
        "notes": [
            "Follow-up on a previously evaluated frozen set; earlier outcomes "
            "did not tune prompts, retrieval, or question selection.",
            "Questions repeat across conditions; they are paired observations, "
            "not independent samples.",
        ],
    }
    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise ValueError(
            f"protocol output directory already exists: {output_dir}"
        ) from exc
    aws_pilot._write_json(output_dir / "protocol.json", protocol)
    return protocol


def _check_protocol_execution(
    protocol: dict[str, Any],
    config: Any,
    prepared: aws_pilot.PreparedExperiment,
) -> None:
    run_config = aws_pilot._run_config(config)
    if run_config != protocol["run_config"]:
        raise ValueError(
            "configured settings differ from frozen protocol: "
            f"{_diff_keys(run_config, protocol['run_config'])}"
        )
    if file_sha256(Path(aws_pilot.__file__).resolve()) != protocol["runner_sha256"]:
        raise ValueError("runner revision differs from frozen protocol")
    for name in _INPUT_NAMES:
        if prepared.inputs[name]["sha256"] != protocol["inputs"][name]["sha256"]:
            raise ValueError(f"input hash differs from frozen protocol: {name}")
    if prepared.experiment.model_dump(mode="json") != protocol["experiment"]:
        raise ValueError("experiment descriptor differs from frozen protocol")
    request_sha = hashlib.sha256(_request_bytes(prepared.requests)).hexdigest()
    if request_sha != protocol["requests_sha256"]:
        raise ValueError("generated requests differ from frozen protocol")
    _check_scoring_key(protocol)


def run(
    *,
    protocol_file: Path,
    config_file: Path,
    pilot_dir: Path,
    output_dir: Path,
    secrets_file: Path | None = None,
    chat_model: Any | None = None,
) -> int:
    pilot_dir = pilot_dir.resolve()
    _check_bundle_files(pilot_dir)
    config = Settings.load(config_file, secrets_file).runtime
    prepared = aws_pilot._prepare_experiment(pilot_dir, config)
    _check_protocol_execution(_read_protocol(protocol_file), config, prepared)
    aws_pilot._validate_chat_config(config)
    return aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir.resolve(),
        config=config,
        chat_model=chat_model,
    )


def _check_protocol_run(manifest: dict[str, Any], protocol: dict[str, Any]) -> None:
    run_config = manifest.get("run_config")
    if not isinstance(run_config, dict) or run_config != protocol["run_config"]:
        raise ValueError(
            "run settings differ from frozen protocol: "
            f"{_diff_keys(run_config or {}, protocol['run_config'])}"
        )
    if manifest.get("runner_sha256") != protocol["runner_sha256"]:
        raise ValueError("run runner revision differs from frozen protocol")
    for name in _INPUT_NAMES:
        if manifest["inputs"][name]["sha256"] != protocol["inputs"][name]["sha256"]:
            raise ValueError(f"run input hash differs from frozen protocol: {name}")
    if manifest.get("experiment") != protocol["experiment"]:
        raise ValueError("run experiment descriptor differs from frozen protocol")
    if manifest.get("requests_sha256") != protocol["requests_sha256"]:
        raise ValueError("run requests differ from frozen protocol")


def _paired_arms(
    rows: list[dict[str, Any]], *, treatment: str, control: str
) -> dict[str, Any]:
    by_question: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["arm"] in {treatment, control}:
            by_question.setdefault(row["example_id"], {})[row["arm"]] = row
    wins: list[str] = []
    losses: list[str] = []
    ties: list[str] = []
    valid_changes: list[str] = []
    invalid_changes: list[str] = []
    for example_id, pair in by_question.items():
        if set(pair) != {treatment, control}:
            raise ValueError(f"incomplete scored pair for {example_id}")
        treated, reference = pair[treatment], pair[control]
        if treated["exact_set_match"] == reference["exact_set_match"]:
            ties.append(example_id)
            continue
        if treated["exact_set_match"]:
            wins.append(example_id)
        else:
            losses.append(example_id)
        if treated["valid_output"] and reference["valid_output"]:
            valid_changes.append(example_id)
        else:
            invalid_changes.append(example_id)
    return {
        "denominator": len(by_question),
        f"{treatment}_wins": wins,
        f"{control}_wins": losses,
        "ties": ties,
        "valid_answer_disagreements": valid_changes,
        "changes_involving_invalid_output": invalid_changes,
    }


def _load_context(
    run_dir: Path, manifest: dict[str, Any], answer_key: Path
) -> dict[str, Any]:
    _ctx_requests, ctx_results, ctx_arms = aws_pilot._load_run(run_dir)
    ctx_manifest = aws_pilot._read_json(run_dir / "manifest.json")
    ctx_config = ctx_manifest.get("run_config") or {}
    for field in _CONTRACT_FIELDS:
        if ctx_manifest.get(field) != manifest.get(field):
            raise ValueError(
                f"historical context is not compatible with this run: {field} differs"
            )
    for name in _INPUT_NAMES:
        if ctx_manifest["inputs"][name]["sha256"] != manifest["inputs"][name]["sha256"]:
            raise ValueError(f"historical context input hash differs: {name}")
    scored_files = ("metrics.json", "scores.jsonl", "summary.md")
    if not all((run_dir / name).is_file() for name in scored_files):
        raise ValueError(
            f"historical context run lacks metrics.json/scores.jsonl/summary.md "
            f"and is left unchanged: {run_dir}"
        )
    ctx_metrics = aws_pilot._read_json(run_dir / "metrics.json")
    if ctx_metrics.get("answer_key_sha256") != file_sha256(answer_key):
        raise ValueError("historical context was scored with a different answer key")
    if ctx_manifest.get("runner_sha256") != file_sha256(
        Path(aws_pilot.__file__).resolve()
    ):
        raise ValueError(
            "historical context runner differs from the current scorer; "
            "saved scores cannot be re-validated"
        )
    with tempfile.TemporaryDirectory(prefix="aws-followup-verify-") as tmp:
        replay = Path(tmp)
        for name in ("manifest.json", "requests.jsonl", "results.jsonl"):
            shutil.copy(run_dir / name, replay / name)
        aws_pilot.score_run(replay, answer_key)
        for name in scored_files:
            if (replay / name).read_bytes() != (run_dir / name).read_bytes():
                raise ValueError(
                    f"historical {name} does not match revalidated scoring "
                    "from raw results"
                )
    ctx_scores = [
        json.loads(line)
        for line in (run_dir / "scores.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return {
        "run_dir": str(run_dir),
        "model": ctx_config.get("model"),
        "provider": ctx_config.get("provider"),
        "started_at": ctx_manifest.get("started_at"),
        "completed_at": ctx_manifest.get("completed_at"),
        "state": ctx_manifest.get("state"),
        "arms": aws_compare._score_metrics(ctx_metrics, ctx_scores),
        "provider_cost_and_latency": aws_compare._cost_and_latency(
            ctx_results, ctx_arms
        ),
        "note": (
            "Different model, execution time and provider state than the "
            "reported run; paired context only, never pooled as independent "
            "observations."
        ),
    }


def _arm_line(arm: str, values: dict[str, Any]) -> str:
    recall = values["support_page_recall"]
    return (
        f"- {arm}: exact {values['exact_set_match']}, "
        f"valid {values['valid_outputs']}, "
        f"support pages {recall['found']}/{recall['total']}, "
        f"questions with any/all references "
        f"{values['questions_with_any_reference']}/"
        f"{values['questions_with_all_references']}, citations "
        f"{values['citation_page_membership']} membership and "
        f"{values['citation_quote_verbatim']} verbatim quotes."
    )


def _pair_lines(pair: dict[str, Any], *, treatment: str, control: str) -> list[str]:
    return [
        f"- {treatment} wins: {len(pair[f'{treatment}_wins'])} {pair[f'{treatment}_wins']}",
        f"- {control} wins: {len(pair[f'{control}_wins'])} {pair[f'{control}_wins']}",
        f"- ties: {len(pair['ties'])}",
        f"- valid answer disagreements: {len(pair['valid_answer_disagreements'])} {pair['valid_answer_disagreements']}",
        f"- changes involving invalid output: {len(pair['changes_involving_invalid_output'])} {pair['changes_involving_invalid_output']}",
    ]


def _report_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# AWS smaller-model follow-up",
        "",
        f"Model: {summary['model']} (provider: {summary['provider']})",
        f"Tokenizer: {summary['tokenizer']}; split: {summary['split']}.",
        f"Questions: {summary['questions']} — paired per question, "
        "not independent observations.",
        "Follow-up on a previously evaluated frozen set; earlier outcomes did "
        "not tune prompts, retrieval, or question selection.",
        "",
        "## Per-arm scores",
    ]
    lines.extend(_arm_line(arm, values) for arm, values in summary["arms"].items())
    for name, pair in summary["paired_exact_match"].items():
        treatment = name.removesuffix("_vs_no_retrieval")
        diagnostic = " (diagnostic)" if treatment == "manual_text" else ""
        lines.extend(
            [
                "",
                f"## {name}{diagnostic} — denominator {pair['denominator']}",
                *_pair_lines(pair, treatment=treatment, control="no_retrieval"),
            ]
        )
    lines.extend(
        [
            "",
            "## Provider cost and latency",
            "Descriptive single-run elapsed time; includes retries and excludes "
            "retrieval and scoring. Known costs only; unknown-cost calls are "
            "counted, so this is not a billing total.",
        ]
    )
    for arm, values in summary["provider_cost_and_latency"].items():
        lines.append(
            f"- {arm}: known cost {values['known_provider_cost_sum']}, "
            f"unknown-cost calls {values['unknown_cost_calls']}, "
            f"median {values['median_elapsed_seconds']}s "
            f"(min {values['min_elapsed_seconds']}, "
            f"max {values['max_elapsed_seconds']}, "
            f"n={values['latency_observations']})"
        )
    context = summary.get("historical_context")
    if context is not None:
        lines.extend(
            [
                "",
                f"## Historical context — {context['model']} "
                f"(run started {context['started_at']})",
                context["note"],
            ]
        )
        lines.extend(_arm_line(arm, values) for arm, values in context["arms"].items())
    lines.extend(["", *summary["notes"], ""])
    return "\n".join(lines)


def report(
    *,
    run_dir: Path,
    answer_key: Path,
    protocol_file: Path,
    output_dir: Path,
    context_run: Path | None = None,
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    output_dir = output_dir.resolve()
    answer_key = answer_key.resolve()
    if output_dir.exists():
        raise ValueError(f"report output directory already exists: {output_dir}")
    if context_run is not None and context_run.resolve() == run_dir:
        raise ValueError("historical context run must differ from the reported run")
    manifest = aws_pilot._read_manifest(run_dir)
    experiment, arms = aws_pilot._manifest_experiment_arms(manifest)
    if not isinstance(experiment, aws_pilot.ThreeTextExperiment) or (
        experiment.split != "test"
    ):
        raise ValueError("follow-up report requires a three_text test run")
    protocol = _read_protocol(protocol_file)
    _check_protocol_run(manifest, protocol)
    if file_sha256(Path(aws_pilot.__file__).resolve()) != protocol["runner_sha256"]:
        raise ValueError("current aws_pilot runner differs from frozen protocol")
    if not answer_key.is_file():
        raise ValueError(f"answer key is missing: {answer_key}")
    if file_sha256(answer_key) != protocol["scoring_key"]["sha256"]:
        raise ValueError("answer key differs from frozen protocol")
    metrics = aws_pilot.score_run(run_dir, answer_key)
    requests = aws_pilot._read_requests(run_dir, manifest, arms)
    results = aws_pilot._read_results(run_dir, requests, arms)
    scored = [
        json.loads(line)
        for line in (run_dir / "scores.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    context = (
        _load_context(context_run.resolve(), manifest, answer_key)
        if context_run is not None
        else None
    )
    observed_models = sorted(
        {
            metadata["model"]
            for row in results
            if isinstance((metadata := row.get("provider_metadata")), dict)
            and isinstance(metadata.get("model"), str)
        }
    )
    summary = {
        "schema_version": 1,
        "kind": "smaller_model_followup",
        "questions": metrics["questions"],
        "split": "test",
        "tokenizer": experiment.tokenizer,
        "model": (manifest.get("run_config") or {}).get("model"),
        "provider": (manifest.get("run_config") or {}).get("provider"),
        "input_sha256": {
            name: manifest["inputs"][name]["sha256"]
            for name in ("questions", "pages", "support_inputs")
        },
        "requests_sha256": manifest["requests_sha256"],
        "paired_exact_match": {
            "keyword_text_vs_no_retrieval": _paired_arms(
                scored, treatment="keyword_text", control="no_retrieval"
            ),
            "manual_text_vs_no_retrieval": _paired_arms(
                scored, treatment="manual_text", control="no_retrieval"
            ),
        },
        "arms": aws_compare._score_metrics(metrics, scored),
        "provider_cost_and_latency": aws_compare._cost_and_latency(results, arms),
        "run_metadata": {
            "state": manifest.get("state"),
            "started_at": manifest.get("started_at"),
            "completed_at": manifest.get("completed_at"),
            "provider_models_observed": observed_models,
        },
        "historical_context": context,
        "notes": [
            "Citation checks are mechanical; semantic citation support needs a "
            "separate manual review.",
            "Provider elapsed time excludes retrieval and scoring and is not "
            "end-to-end latency.",
            "Costs with unknown values are not a complete billing total.",
            "One run per model; provider drift is possible. No significance or "
            "speedup claim.",
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=False)
    aws_pilot._write_json(output_dir / "report.json", summary)
    (output_dir / "report.md").write_text(_report_markdown(summary), encoding="utf-8")
    return summary


def _preflight_command(args: argparse.Namespace) -> int:
    protocol = preflight(
        config_file=Path(args.config_file),
        pilot_dir=Path(args.pilot_dir),
        historical_run=Path(args.historical_run),
        answer_key=Path(args.answer_key),
        output_dir=Path(args.output_dir),
    )
    print(
        f"Wrote frozen follow-up protocol for {protocol['counts']['requests']} "
        f"requests to {Path(args.output_dir).resolve()}"
    )
    return 0


def _run_command(args: argparse.Namespace) -> int:
    failed = run(
        protocol_file=Path(args.protocol),
        config_file=Path(args.config_file),
        pilot_dir=Path(args.pilot_dir),
        output_dir=Path(args.output_dir),
        secrets_file=Path(args.secrets_file) if args.secrets_file else None,
    )
    print(f"Wrote AWS follow-up run to {Path(args.output_dir).resolve()}")
    if failed:
        print("One or more provider calls failed; see results.jsonl.", file=sys.stderr)
    return failed


def _report_command(args: argparse.Namespace) -> int:
    summary = report(
        run_dir=Path(args.run_dir),
        answer_key=Path(args.answer_key),
        protocol_file=Path(args.protocol),
        output_dir=Path(args.output_dir),
        context_run=Path(args.context_run) if args.context_run else None,
    )
    pair = summary["paired_exact_match"]["keyword_text_vs_no_retrieval"]
    print(
        f"Wrote follow-up report for {summary['questions']} questions to "
        f"{Path(args.output_dir).resolve()}: retrieval wins "
        f"{len(pair['keyword_text_wins'])}, losses "
        f"{len(pair['no_retrieval_wins'])}, ties {len(pair['ties'])}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepare and report the smaller-model AWS follow-up run."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    pre = subparsers.add_parser(
        "preflight",
        help="Verify the follow-up request contract offline and freeze the protocol.",
    )
    pre.add_argument("--config-file", required=True)
    pre.add_argument("--pilot-dir", required=True)
    pre.add_argument("--historical-run", required=True)
    pre.add_argument("--answer-key", required=True)
    pre.add_argument("--output-dir", required=True)
    pre.set_defaults(func=_preflight_command)
    exe = subparsers.add_parser(
        "run",
        help="Run the paid follow-up calls, bound to a frozen protocol.",
    )
    exe.add_argument("--protocol", required=True)
    exe.add_argument("--config-file", required=True)
    exe.add_argument("--pilot-dir", required=True)
    exe.add_argument("--output-dir", required=True)
    exe.add_argument("--secrets-file", default=None)
    exe.set_defaults(func=_run_command)
    rep = subparsers.add_parser(
        "report", help="Score a completed follow-up run and write the report."
    )
    rep.add_argument("--run-dir", required=True)
    rep.add_argument("--answer-key", required=True)
    rep.add_argument("--protocol", required=True)
    rep.add_argument("--context-run", default=None)
    rep.add_argument("--output-dir", required=True)
    rep.set_defaults(func=_report_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return cast("int", args.func(args))
    except Exception as exc:
        print(f"AWS follow-up error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
