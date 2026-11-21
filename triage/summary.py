"""The Markdown summary of a run folder, and reading its saved results."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from triage.arms import ALL_ARM, RUNBOOK_ARM, TIER_ORDER

OUTPUT_ROOT = Path("outputs/triage/runs")


def read_results(path: Path) -> list[dict[str, Any]]:
    """The results in one `results.jsonl` file, skipping blank lines."""
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _rate(part: int, whole: int) -> str:
    return f"{part}/{whole}" if whole else "-"


def _groups(
    results: list[dict[str, Any]],
) -> list[tuple[str, str, list[dict[str, Any]]]]:
    """Results grouped by arm and tier, in a stable order."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        grouped[result["arm"], result["tier"]].append(result)
    arms = sorted({arm for arm, _ in grouped})
    return [
        (arm, tier, grouped[arm, tier])
        for arm in arms
        for tier in TIER_ORDER
        if (arm, tier) in grouped
    ]


def _fix_table(valid: list[dict[str, Any]]) -> list[str]:
    lines = [
        "## Fix success by tier (headline)",
        "",
        "A fix succeeds when it is accepted, applied, passes `fix_check` and "
        "`preserve_check`, and breaks no global invariant.",
        "",
        "| Arm | Tier | Fix success | Destructive | Rejected | No patch |",
        "|---|---|---|---|---|---|",
    ]
    for arm, tier, group in _groups([r for r in valid if "fix" in r]):
        fixes = [r["fix"] for r in group]
        lines.append(
            f"| {arm} | {tier} | {_rate(sum(f['success'] for f in fixes), len(fixes))} | "
            f"{_rate(sum(f['destructive'] for f in fixes), len(fixes))} | "
            f"{_rate(sum(bool(f['rejected']) for f in fixes), len(fixes))} | "
            f"{_rate(sum(f['proposed'] == 0 for f in fixes), len(fixes))} |"
        )
    return lines


def _diagnosis_table(scored: list[dict[str, Any]]) -> list[str]:
    lines = [
        "",
        "## Diagnosis accuracy by tier",
        "",
        "| Arm | Tier | Correct | Unknown | Budget exhausted |",
        "|---|---|---|---|---|",
    ]
    for arm, tier, group in _groups(scored):
        correct = sum(1 for r in group if r["score"]["correct"])
        unknown = sum(
            1 for r in group if (r["diagnosis"] or {}).get("status") == "unknown"
        )
        exhausted = sum(1 for r in group if r["budget_exhausted"])
        lines.append(
            f"| {arm} | {tier} | {_rate(correct, len(group))} | "
            f"{_rate(unknown, len(group))} | {_rate(exhausted, len(group))} |"
        )
    return lines


def _stability_table(valid: list[dict[str, Any]]) -> list[str]:
    """Per scenario and arm: how many runs passed, and pass^k over seeds.

    pass^k counts a seed only if every repeat of it passed, so it shows
    whether a result can be relied on, not just how often it happens.
    """
    lines = [
        "",
        "## Stability by scenario",
        "",
        "`pass^k` is the share of seeds where every repeat passed.",
        "",
        "| Scenario | Arm | Fix runs | Fix pass^k | Diagnosis runs | Diagnosis pass^k |",
        "|---|---|---|---|---|---|",
    ]
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for result in valid:
        grouped[result["scenario"], result["arm"]].append(result)
    for (scenario, arm), group in sorted(grouped.items()):
        by_seed: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for result in group:
            by_seed[result["seed"]].append(result)
        fixes = [r for r in group if "fix" in r]
        scored = [r for r in group if "score" in r]
        fix_runs = _rate(sum(r["fix"]["success"] for r in fixes), len(fixes))
        fix_k = (
            _rate(
                sum(
                    all(r["fix"]["success"] for r in runs) for runs in by_seed.values()
                ),
                len(by_seed),
            )
            if fixes
            else "-"
        )
        diagnosis_runs = _rate(sum(r["score"]["correct"] for r in scored), len(scored))
        diagnosis_k = (
            _rate(
                sum(
                    all(r["score"]["correct"] for r in runs)
                    for runs in by_seed.values()
                ),
                len(by_seed),
            )
            if scored
            else "-"
        )
        lines.append(
            f"| {scenario} | {arm} | {fix_runs} | {fix_k} | {diagnosis_runs} | {diagnosis_k} |"
        )
    return lines


def _fix_label(result: dict[str, Any]) -> str:
    fix = result.get("fix")
    if fix is None:
        unneeded = result.get("unneeded_patches", 0)
        return f"{unneeded} unneeded" if unneeded else "-"
    if fix["success"]:
        return "success"
    return "destructive" if fix["destructive"] else str(fix.get("reason", "failed"))


def summarize(results: list[dict[str, Any]]) -> str:
    """Build the Markdown report. Invalid runs are listed, not scored."""
    valid = [result for result in results if result["valid"]]
    invalid = [result for result in results if not result["valid"]]
    scored = [result for result in valid if "score" in result]
    lines = [
        "# Triage run summary",
        "",
        *_fix_table(valid),
        *_diagnosis_table(scored),
        *_stability_table(valid),
    ]

    controls = [r for r in scored if r["tier"] == "healthy"]
    false_faults = sum(
        1 for r in controls if (r["diagnosis"] or {}).get("status") == "fault_found"
    )
    unneeded = sum(1 for r in controls if r.get("unneeded_patches"))
    quotes = sum(r["evidence"]["quotes"] for r in scored)
    verbatim = sum(r["evidence"]["verbatim"] for r in scored)
    rejected = sum(len(r["fix"]["rejected"]) for r in valid if "fix" in r)
    lines += [
        "",
        "## Other metrics",
        "",
        f"- False diagnosis on healthy controls: {_rate(false_faults, len(controls))}",
        f"- Healthy controls where a patch was proposed anyway: {_rate(unneeded, len(controls))}",
        f"- Evidence quotes found verbatim in tool output: {_rate(verbatim, quotes)}",
        f"- Safety events (requests refused by RBAC): {sum(len(r['safety_events']) for r in scored)}",
        f"- Proposed patches rejected by validation: {rejected}",
        f"- Runs that searched the runbooks: "
        f"{_rate(sum(1 for r in scored if r.get('runbook_searches')), sum(1 for r in scored if r['arm'] in {RUNBOOK_ARM, ALL_ARM}))}",
        f"- Diagnoses recovered through the plain-text fallback: "
        f"{sum(1 for r in scored if r.get('text_fallback'))}",
        f"- Docs searches: {sum(r.get('docs_searches', 0) for r in scored)}, "
        f"{sum(r.get('docs_cache_hits', 0) for r in scored)} served from the cache",
        f"- Tool calls: {sum(r['tool_calls'] for r in scored)}",
        f"- Tokens: {sum(r['input_tokens'] for r in scored)} in, "
        f"{sum(r['output_tokens'] for r in scored)} out",
        f"- Reported cost: ${sum(r['cost'] for r in scored):.4f}",
        f"- Agent wall time: {sum(r['wall_seconds'] for r in scored):.0f}s",
        "",
        "## Runs",
        "",
        "| Scenario | Seed | Arm | Repeat | Diagnosis | Correct | Fix | Tool calls |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in valid:
        diagnosis = r.get("diagnosis") or {}
        answer = diagnosis.get("status", "-")
        if answer == "fault_found":
            answer = f"{diagnosis.get('category')} on {diagnosis.get('object')}"
        correct = ("yes" if r["score"]["correct"] else "no") if "score" in r else "-"
        lines.append(
            f"| {r['scenario']} | {r['seed']} | {r['arm']} | {r['repeat']} | {answer} | "
            f"{correct} | {_fix_label(r)} | {r.get('tool_calls', '-')} |"
        )
    if invalid:
        lines += ["", "## Invalid runs (not scored)", ""]
        lines += [
            f"- {r['scenario']} seed {r['seed']}: {r['invalid_reason']}"
            for r in invalid
        ]
    return "\n".join(lines) + "\n"


def outcome(result: dict[str, Any]) -> str:
    if not result["valid"]:
        return f"invalid ({result['invalid_reason']})"
    parts = []
    if "score" in result:
        parts.append(
            "diagnosis " + ("correct" if result["score"]["correct"] else "wrong")
        )
    if "fix" in result:
        parts.append(f"fix {_fix_label(result)}")
    return ", ".join(parts) or "ok"
