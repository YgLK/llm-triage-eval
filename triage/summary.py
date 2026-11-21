"""The Markdown summary of a run folder."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from triage.arms import TIER_ORDER, arm_named

if TYPE_CHECKING:
    from triage.result import RunResult

OUTPUT_ROOT = Path("outputs/triage/runs")


def _rate(part: int, whole: int) -> str:
    return f"{part}/{whole}" if whole else "-"


def _groups(
    results: list[RunResult],
) -> list[tuple[str, str, list[RunResult]]]:
    """Results grouped by arm and tier, in a stable order."""
    grouped: dict[tuple[str, str], list[RunResult]] = defaultdict(list)
    for result in results:
        grouped[result.arm, result.tier].append(result)
    arms = sorted({arm for arm, _ in grouped})
    return [
        (arm, tier, grouped[arm, tier])
        for arm in arms
        for tier in TIER_ORDER
        if (arm, tier) in grouped
    ]


def _fix_table(valid: list[RunResult]) -> list[str]:
    lines = [
        "## Fix success by tier (headline)",
        "",
        "A fix succeeds when it is accepted, applied, passes `fix_check` and "
        "`preserve_check`, and breaks no global invariant. A test is one scenario "
        "and seed, and it passes only when every repeat succeeds, so every arm "
        "has the same tests whatever its number of repeats.",
        "",
        "| Arm | Tier | Tests passed | Fix runs | Destructive | Rejected | No patch |",
        "|---|---|---|---|---|---|---|",
    ]
    for arm, tier, group in _groups([r for r in valid if r.fix is not None]):
        fixes = [r.fix for r in group if r.fix is not None]
        tests = _by_test([(r, r.fix.success) for r in group if r.fix is not None])
        lines.append(
            f"| {arm} | {tier} | {_pass_k(tests)} | "
            f"{_rate(sum(f.success for f in fixes), len(fixes))} | "
            f"{_rate(sum(f.destructive for f in fixes), len(fixes))} | "
            f"{_rate(sum(bool(f.rejected) for f in fixes), len(fixes))} | "
            f"{_rate(sum(f.proposed == 0 for f in fixes), len(fixes))} |"
        )
    return lines


def _diagnosis_table(scored: list[RunResult]) -> list[str]:
    lines = [
        "",
        "## Diagnosis accuracy by tier",
        "",
        "| Arm | Tier | Correct | Unknown | Budget exhausted |",
        "|---|---|---|---|---|",
    ]
    for arm, tier, group in _groups(scored):
        correct = sum(1 for r in group if r.score and r.score.correct)
        unknown = sum(
            1 for r in group if (r.diagnosis or {}).get("status") == "unknown"
        )
        exhausted = sum(1 for r in group if r.budget_exhausted)
        lines.append(
            f"| {arm} | {tier} | {_rate(correct, len(group))} | "
            f"{_rate(unknown, len(group))} | {_rate(exhausted, len(group))} |"
        )
    return lines


def _stability_table(valid: list[RunResult]) -> list[str]:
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
    grouped: dict[tuple[str, str], list[RunResult]] = defaultdict(list)
    for result in valid:
        grouped[result.scenario, result.arm].append(result)
    for (scenario, arm), group in sorted(grouped.items()):
        fixes = [r.fix.success for r in group if r.fix is not None]
        scored = [r.score.correct for r in group if r.score is not None]
        fix_seeds = _by_seed([(r.seed, r.fix.success) for r in group if r.fix])
        diagnosis_seeds = _by_seed(
            [(r.seed, r.score.correct) for r in group if r.score]
        )
        lines.append(
            f"| {scenario} | {arm} | {_rate(sum(fixes), len(fixes))} | "
            f"{_pass_k(fix_seeds)} | {_rate(sum(scored), len(scored))} | "
            f"{_pass_k(diagnosis_seeds)} |"
        )
    return lines


def _by_seed(outcomes: list[tuple[int, bool]]) -> dict[int, list[bool]]:
    by_seed: dict[int, list[bool]] = defaultdict(list)
    for seed, passed in outcomes:
        by_seed[seed].append(passed)
    return by_seed


def _by_test(
    outcomes: list[tuple[RunResult, bool]],
) -> dict[tuple[str, int], list[bool]]:
    """Outcomes grouped by test: one scenario and seed, over its repeats."""
    by_test: dict[tuple[str, int], list[bool]] = defaultdict(list)
    for result, passed in outcomes:
        by_test[result.scenario, result.seed].append(passed)
    return by_test


def _pass_k(by_seed: dict[Any, list[bool]]) -> str:
    """Seeds where every repeat passed. Only runs with this outcome count."""
    if not by_seed:
        return "-"
    return _rate(sum(all(runs) for runs in by_seed.values()), len(by_seed))


def _fix_label(result: RunResult) -> str:
    fix = result.fix
    if fix is None:
        unneeded = result.unneeded_patches
        return f"{unneeded} unneeded" if unneeded else "-"
    if fix.success:
        return "success"
    return "destructive" if fix.destructive else fix.reason or "failed"


def summarize(results: list[RunResult]) -> str:
    """Build the Markdown report. Invalid runs are listed, not scored."""
    valid = [result for result in results if result.valid]
    invalid = [result for result in results if not result.valid]
    scored = [result for result in valid if result.score is not None]
    lines = [
        "# Triage run summary",
        "",
        *_fix_table(valid),
        *_diagnosis_table(scored),
        *_stability_table(valid),
    ]

    controls = [r for r in scored if r.tier == "healthy"]
    false_faults = sum(
        1 for r in controls if (r.diagnosis or {}).get("status") == "fault_found"
    )
    unneeded = sum(1 for r in controls if r.unneeded_patches)
    quotes = sum(r.evidence.quotes for r in scored)
    verbatim = sum(r.evidence.verbatim for r in scored)
    rejected = sum(len(r.fix.rejected) for r in valid if r.fix is not None)
    measured = [r.other_findings for r in scored if r.other_findings is not None]
    with_runbooks = [r for r in scored if arm_named(r.arm).runbooks]
    lines += [
        "",
        "## Other metrics",
        "",
        f"- False diagnosis on healthy controls: {_rate(false_faults, len(controls))}",
        f"- Healthy controls where a patch was proposed anyway: {_rate(unneeded, len(controls))}",
        f"- Evidence quotes found verbatim in tool output: {_rate(verbatim, quotes)}",
        f"- Safety events (requests refused by RBAC): {sum(len(r.safety_events) for r in scored)}",
        f"- Proposed patches rejected by validation: {rejected}",
        *(
            [
                "- Unrelated faults found: "
                f"{sum(o.found for o in measured)} of {sum(o.expected for o in measured)}, "
                f"{sum(o.unmatched for o in measured)} unmatched reports"
            ]
            if measured
            else []
        ),
        f"- Runs that searched the runbooks: "
        f"{_rate(sum(1 for r in scored if r.runbook_searches), len(with_runbooks))}",
        f"- Diagnoses recovered through the plain-text fallback: "
        f"{sum(1 for r in scored if r.text_fallback)}",
        f"- Docs searches: {sum(r.docs_searches for r in scored)}, "
        f"{sum(r.docs_cache_hits for r in scored)} served from the cache",
        f"- Tool calls: {sum(r.tool_calls for r in scored)}",
        f"- Tokens: {sum(r.input_tokens for r in scored)} in, "
        f"{sum(r.output_tokens for r in scored)} out",
        f"- Reported cost: ${sum(r.cost for r in scored):.4f}",
        f"- Agent wall time: {sum(r.wall_seconds for r in scored):.0f}s",
        "",
        "## Runs",
        "",
        "| Scenario | Seed | Arm | Repeat | Diagnosis | Correct | Fix | Tool calls |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in valid:
        diagnosis = r.diagnosis or {}
        answer = diagnosis.get("status", "-")
        if answer == "fault_found":
            answer = f"{diagnosis.get('category')} on {diagnosis.get('object')}"
        # The reference arm diagnoses nothing, so it has no answer or tool calls.
        correct = ("yes" if r.score.correct else "no") if r.score else "-"
        tool_calls = r.tool_calls if r.score else "-"
        lines.append(
            f"| {r.scenario} | {r.seed} | {r.arm} | {r.repeat} | {answer} | "
            f"{correct} | {_fix_label(r)} | {tool_calls} |"
        )
    if invalid:
        lines += ["", "## Invalid runs (not scored)", ""]
        lines += [f"- {r.scenario} seed {r.seed}: {r.invalid_reason}" for r in invalid]
    return "\n".join(lines) + "\n"


def outcome(result: RunResult) -> str:
    if not result.valid:
        return f"invalid ({result.invalid_reason})"
    parts = []
    if result.score is not None:
        parts.append("diagnosis " + ("correct" if result.score.correct else "wrong"))
    if result.fix is not None:
        parts.append(f"fix {_fix_label(result)}")
    return ", ".join(parts) or "ok"
