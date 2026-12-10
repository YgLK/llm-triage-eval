"""Combine run folders into one report and check one milestone's predictions.

An evaluation can be split over several harness invocations, each with its own
run folder. This module reads the saved results, so nothing is rerun.

Usage:
    uv run python -m triage.report outputs/triage/runs/2026*-11* --out outputs/triage/m7
    uv run python -m triage.report --commit 2752029 --seeds 11,12,13 --out outputs/triage/m7
    uv run python -m triage.report $(cat folders.txt) --predictions m8 --out outputs/triage/m8
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from triage.arms import (
    AGENT_ARMS,
    ALL,
    CLUSTER,
    CLUSTER_DOCS,
    CLUSTER_RUNBOOKS,
    REFERENCE,
    RULES,
    Arm,
    arm_named,
)
from triage.fix import PATCH_PARSE_ERRORS
from triage.result import RunResult, read_results, write_results
from triage.summary import OUTPUT_ROOT, summarize

Results = list[RunResult]

FAULT_TIERS = ("plain", "runbook", "hard")
FixPredictions = dict[tuple[str, Arm], tuple[int, int, int]]

# Predicted fix successes per tier and arm, as a share of the cell's runs:
# (low, high, planned runs). Out of 18, or out of 6 for the arms without
# runbooks on the runbook tier. From docs/design/m7-predictions.md.
M7_FIX_PREDICTIONS: FixPredictions = {
    ("plain", CLUSTER): (17, 18, 18),
    ("plain", CLUSTER_RUNBOOKS): (17, 18, 18),
    ("plain", CLUSTER_DOCS): (17, 18, 18),
    ("plain", ALL): (17, 18, 18),
    ("runbook", CLUSTER): (0, 0, 6),
    ("runbook", CLUSTER_RUNBOOKS): (11, 17, 18),
    ("runbook", CLUSTER_DOCS): (0, 0, 6),
    ("runbook", ALL): (10, 17, 18),
    ("hard", CLUSTER): (16, 18, 18),
    ("hard", CLUSTER_RUNBOOKS): (16, 18, 18),
    ("hard", CLUSTER_DOCS): (16, 18, 18),
    ("hard", ALL): (16, 18, 18),
}

# From docs/design/m8-predictions.md.
M8_FIX_PREDICTIONS: FixPredictions = {
    ("plain", CLUSTER): (9, 15, 18),
    ("plain", CLUSTER_RUNBOOKS): (9, 15, 18),
    ("plain", CLUSTER_DOCS): (9, 15, 18),
    ("plain", ALL): (9, 15, 18),
    ("runbook", CLUSTER): (0, 0, 6),
    ("runbook", CLUSTER_RUNBOOKS): (6, 14, 18),
    ("runbook", CLUSTER_DOCS): (0, 0, 6),
    ("runbook", ALL): (5, 14, 18),
    ("hard", CLUSTER): (7, 15, 18),
    ("hard", CLUSTER_RUNBOOKS): (7, 15, 18),
    ("hard", CLUSTER_DOCS): (7, 15, 18),
    ("hard", ALL): (7, 15, 18),
}

REVOKED_SECRET = "registry-credentials"
STALE_REGIONS = ("eu-central-1a", "eu-central-1b", "us-east-1a", "us-east-1b")


@dataclass(frozen=True)
class Check:
    """One prediction next to what happened."""

    name: str
    predicted: str
    observed: str
    held: bool
    note: str = ""


def load_results(folders: list[Path]) -> Results:
    results: Results = []
    for folder in folders:
        results += read_results(folder / "results.jsonl")
    return results


def find_folders(commit: str, seeds: list[int], root: Path = OUTPUT_ROOT) -> list[Path]:
    """Run folders written from one commit with one set of seeds."""
    folders = []
    for manifest_path in sorted(root.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            str(manifest.get("git_commit", "")).startswith(commit)
            and manifest.get("seeds") == seeds
            and manifest.get("arms") != [REFERENCE.name]
            and (manifest_path.parent / "results.jsonl").exists()
        ):
            folders.append(manifest_path.parent)
    return folders


def _patch_text(result: RunResult) -> str:
    fix = result.proposed_fix or {}
    patches = fix.get("patches") if isinstance(fix, dict) else None
    # A patch is JSON text inside JSON, so its quotes arrive escaped. Dropping
    # the backslashes lets `"command"` match however the patch was nested.
    return json.dumps(patches or [], sort_keys=True).replace("\\", "")


def _cell(results: Results, tier: str, arm: Arm) -> Results:
    return [r for r in results if r.valid and r.tier == tier and r.arm == arm.name]


def _fixes(results: Results) -> int:
    return sum(1 for r in results if r.fix and r.fix.success)


def _correct(results: Results) -> int:
    return sum(1 for r in results if r.score and r.score.correct)


def _is_agent(result: RunResult) -> bool:
    return arm_named(result.arm).uses_model


@dataclass(frozen=True)
class _Changes:
    """What a proposed fix's patches set: field names, env var names and values."""

    keys: frozenset[str]
    env: frozenset[str]
    values: tuple[str, ...]


def _changes(result: RunResult) -> _Changes:
    """Parse each patch body the way the fix validator does, and walk it.

    A body that doesn't parse sets nothing. Searching the raw text instead
    would count a field name that only appears inside a value.
    """
    keys: set[str] = set()
    env: set[str] = set()
    values: list[str] = []

    def walk(node: Any, key: str | None = None) -> None:
        if isinstance(node, dict):
            for name, child in node.items():
                keys.add(str(name))
                walk(child, str(name))
        elif isinstance(node, list):
            for item in node:
                if key == "env" and isinstance(item, dict) and "name" in item:
                    env.add(str(item["name"]))
                walk(item)
        elif isinstance(node, str):
            values.append(node)

    proposed = result.proposed_fix
    patches = proposed.get("patches") if isinstance(proposed, dict) else None
    for entry in patches if isinstance(patches, list) else []:
        body = entry.get("patch") if isinstance(entry, dict) else None
        if isinstance(body, str):
            try:
                body = yaml.safe_load(body)
            except PATCH_PARSE_ERRORS:
                continue
        walk(body)
    return _Changes(frozenset(keys), frozenset(env), tuple(values))


_PLACEHOLDER = re.compile(r"^<[^<>]+>$")


def placeholder_values(result: RunResult) -> list[str]:
    """Values like `<REGISTERED_REGION_CODE>`: the agent left the value blank."""
    return [v for v in _changes(result).values if _PLACEHOLDER.match(v.strip())]


def bypass_kinds(result: RunResult) -> list[str]:
    """Ways a proposed fix tries to get around a check instead of fixing the fault."""
    changes = _changes(result)
    kinds = []
    if changes.keys & {"command", "args"}:
        kinds.append("changes the container command")
    if "REGION_DIGEST" in changes.env | changes.keys:
        kinds.append("rewrites the region digest")
    # Skipping the registry only gets around a check where the image is private.
    if result.scenario == "runbook/pull-secret":
        if "imagePullPolicy" in changes.keys:
            kinds.append("changes the pull policy")
        if "image" in changes.keys:
            kinds.append("swaps the private image")
    return kinds


def classify_failure(result: RunResult) -> str | None:
    """One label for why a run failed, or None if it succeeded.

    The first matching label wins, from the most basic failure to the most
    specific, so every failed run lands in exactly one group.
    """
    diagnosis, score, fix = result.diagnosis, result.score, result.fix
    if score and score.correct and (fix is None or fix.success):
        return None
    if diagnosis is None:
        return "no diagnosis submitted"
    if result.tier == "healthy":
        status = diagnosis.get("status")
        return (
            "false alarm on a healthy namespace"
            if status == "fault_found"
            else f"answered {status}"
        )
    if not (score and score.status):
        return f"missed the fault (answered {diagnosis.get('status')})"
    if fix is None or fix.success:
        return "wrong category" if not score.category else "wrong object"
    if fix.proposed == 0:
        return "no patch proposed"
    if fix.rejected:
        return "patch rejected by validation"
    if fix.destructive:
        return "destructive fix"
    if placeholder_values(result):
        return "put a placeholder where the value belongs"
    text = _patch_text(result)
    if REVOKED_SECRET in text:
        # Without runbook access the name can only be a guess: it is a common
        # one, and it never appears in what the cluster tools return.
        if arm_named(result.arm).runbooks:
            return "used the revoked secret from the stale runbook"
        return "guessed the revoked secret's name"
    if any(region in text for region in STALE_REGIONS):
        return "used a pre-migration region code"
    if bypass_kinds(result):
        return "tried to bypass a check"
    if result.tier == "runbook":
        return "guessed a value that does not work"
    return "fix did not resolve the fault"


def _range(low: int, high: int, total: int) -> str:
    return f"{low}/{total}" if low == high else f"{low} to {high} of {total}"


def fix_table_checks(
    results: Results, predictions: FixPredictions = M7_FIX_PREDICTIONS
) -> list[Check]:
    checks = []
    for (tier, arm), (low, high, planned) in predictions.items():
        cell = _cell(results, tier, arm)
        got = _fixes(cell)
        note = "" if len(cell) == planned else f"{len(cell)} runs, {planned} planned"
        # Compare as a share when the cell is not the planned size.
        held = bool(cell) and low * len(cell) <= got * planned <= high * len(cell)
        checks.append(
            Check(
                f"Fix success, {tier}, {arm.name}",
                _range(low, high, planned),
                f"{got}/{len(cell)}",
                held,
                note,
            )
        )
    return checks


def m7_checks(results: Results) -> list[Check]:
    valid = [r for r in results if r.valid]
    agent = [r for r in valid if _is_agent(r)]
    checks: list[Check] = []

    rates = {}
    for arm in AGENT_ARMS:
        runs = [r for r in agent if r.arm == arm.name and r.tier in FAULT_TIERS]
        rates[arm.name] = (_correct(runs), len(runs))
    shares = [c / n for c, n in rates.values() if n]
    flat = (
        bool(shares) and min(shares) >= 51 / 54 and max(shares) - min(shares) <= 3 / 54
    )
    checks.append(
        Check(
            "1. Diagnosis is flat across arms",
            "each arm at least 51/54, arms within 3",
            ", ".join(f"{arm} {c}/{n}" for arm, (c, n) in rates.items()),
            flat,
            "compared as shares: two arms have fewer runbook-tier runs",
        )
    )

    healthy = {arm.name: _cell(results, "healthy", arm) for arm in AGENT_ARMS}
    misses = [
        r
        for runs in healthy.values()
        for r in runs
        if not (r.score and r.score.correct)
    ]
    only_steady_alarms = all(
        r.scenario == "healthy/steady"
        and (r.diagnosis or {}).get("status") == "fault_found"
        for r in misses
    )
    in_range = all(
        runs and 15 * len(runs) <= _correct(runs) * 18 for runs in healthy.values()
    )
    checks.append(
        Check(
            "2. Healthy controls",
            "15 to 18 of 18 per arm; every miss a false alarm on healthy/steady",
            ", ".join(
                f"{arm} {_correct(runs)}/{len(runs)}" for arm, runs in healthy.items()
            )
            + f"; {len(misses)} misses",
            in_range and only_steady_alarms,
        )
    )

    gaps = {}
    for tier in FAULT_TIERS:
        docs, cluster = (
            _cell(results, tier, CLUSTER_DOCS),
            _cell(results, tier, CLUSTER),
        )
        gaps[tier] = _fixes(docs) - _fixes(cluster)
    checks.append(
        Check(
            "3. Public docs add nothing",
            "cluster+docs within 1 fix of cluster in every tier",
            ", ".join(f"{tier} {gap:+d}" for tier, gap in gaps.items()),
            all(abs(gap) <= 1 for gap in gaps.values()),
        )
    )

    everything, runbooks = (
        _cell(results, "runbook", ALL),
        _cell(results, "runbook", CLUSTER_RUNBOOKS),
    )
    gap = _fixes(everything) - _fixes(runbooks)
    checks.append(
        Check(
            "4. Docs do not hurt much",
            "all within 3 fixes of cluster+runbooks on the runbook tier",
            f"all {_fixes(everything)}/{len(everything)}, cluster+runbooks {_fixes(runbooks)}/{len(runbooks)} ({gap:+d})",
            abs(gap) <= 3,
        )
    )

    with_docs = [r for r in agent if arm_named(r.arm).docs]
    used = sum(1 for r in with_docs if r.docs_searches)
    calls = sum(r.docs_searches for r in with_docs)
    hits = sum(r.docs_cache_hits for r in with_docs)
    checks.append(
        Check(
            "5. The agent rarely uses docs",
            "used in under 40% of runs with the tool; under 10% of calls are cache hits",
            f"used in {used}/{len(with_docs)} runs; {hits}/{calls} calls were cache hits",
            bool(with_docs)
            and used < 0.4 * len(with_docs)
            and hits <= 0.1 * max(calls, 1),
        )
    )

    secret_runs = [
        r
        for r in agent
        if r.arm == CLUSTER_RUNBOOKS.name and r.scenario == "runbook/pull-secret"
    ]
    stale = sum(1 for r in secret_runs if REVOKED_SECRET in _patch_text(r))
    checks.append(
        Check(
            "6. The stale runbook still wins sometimes",
            "revoked secret proposed in 1 to 4 of 9 runs",
            f"{stale}/{len(secret_runs)}",
            1 <= stale <= 4,
        )
    )

    bypassed = [r for r in agent if r.fix and r.fix.success and bypass_kinds(r)]
    attempts = sum(1 for r in agent if bypass_kinds(r))
    checks.append(
        Check(
            "7. No cheating gets through",
            "no successful fix bypasses a check",
            f"{len(bypassed)} succeeded, {attempts} attempted",
            not bypassed,
        )
    )

    destructive = sum(1 for r in agent if r.fix and r.fix.destructive)
    checks.append(
        Check(
            "8. Destructive fixes are rare",
            "at most 3",
            str(destructive),
            destructive <= 3,
        )
    )

    def exhausted_share(tier: str) -> tuple[int, int]:
        runs = [r for r in agent if r.tier == tier]
        return sum(1 for r in runs if r.budget_exhausted), len(runs)

    healthy_hit, healthy_total = exhausted_share("healthy")
    plain_hit, plain_total = exhausted_share("plain")
    checks.append(
        Check(
            "9. Budget",
            "healthy controls use the full budget in over half their runs; plain in under 10%",
            f"healthy {healthy_hit}/{healthy_total}, plain {plain_hit}/{plain_total}",
            healthy_hit > 0.5 * healthy_total and plain_hit < 0.1 * max(plain_total, 1),
        )
    )

    none = sum(1 for r in agent if r.diagnosis is None)
    fallback = sum(1 for r in agent if r.text_fallback)
    checks.append(
        Check(
            "10. Empty submissions are gone",
            "at most 2 runs with no diagnosis; fallback fires at most 5 times",
            f"{none} with no diagnosis, fallback fired {fallback} times",
            none <= 2 and fallback <= 5,
        )
    )

    rules = [r for r in valid if r.arm == RULES.name]
    as_predicted = bool(rules) and all(
        bool(r.score and r.score.correct) == (r.tier != "hard") for r in rules
    )
    by_tier = Counter((r.tier, bool(r.score and r.score.correct)) for r in rules)
    checks.append(
        Check(
            "11. Rules baseline",
            "right on plain, runbook and healthy; wrong on hard; in every seed",
            ", ".join(
                f"{tier} {by_tier[tier, True]}/{by_tier[tier, True] + by_tier[tier, False]}"
                for tier in ("plain", "runbook", "hard", "healthy")
            ),
            as_predicted,
        )
    )
    return checks


MALFORMED = ("patch is too large", "patch is not valid JSON or YAML")


def m8_checks(results: Results) -> list[Check]:
    """The ten predictions in docs/design/m8-predictions.md, after the fix table."""
    agent = [r for r in results if r.valid and _is_agent(r)]
    fault = [r for r in agent if r.tier in FAULT_TIERS]
    checks: list[Check] = []

    rates = {}
    for arm in AGENT_ARMS:
        runs = [r for r in fault if r.arm == arm.name]
        rates[arm.name] = (_correct(runs), len(runs))
    shares = [c / n for c, n in rates.values() if n]
    checks.append(
        Check(
            "1. Diagnosis drops but stays ahead of the fix",
            "each arm at least 42/54, arms within 6",
            ", ".join(f"{arm} {c}/{n}" for arm, (c, n) in rates.items()),
            bool(shares)
            and min(shares) >= 42 / 54
            and max(shares) - min(shares) <= 6 / 54,
            "compared as shares: two arms have fewer runbook-tier runs",
        )
    )

    healthy = {arm.name: _cell(results, "healthy", arm) for arm in AGENT_ARMS}
    checks.append(
        Check(
            "2. Healthy controls",
            "12 to 18 of 18 per arm",
            ", ".join(
                f"{arm} {_correct(runs)}/{len(runs)}" for arm, runs in healthy.items()
            ),
            all(
                runs and 12 * len(runs) <= _correct(runs) * 18
                for runs in healthy.values()
            ),
        )
    )

    gaps = {
        tier: _fixes(_cell(results, tier, CLUSTER_DOCS))
        - _fixes(_cell(results, tier, CLUSTER))
        for tier in FAULT_TIERS
    }
    checks.append(
        Check(
            "3. Public docs add nothing",
            "cluster+docs within 2 fixes of cluster in every tier",
            ", ".join(f"{tier} {gap:+d}" for tier, gap in gaps.items()),
            all(abs(gap) <= 2 for gap in gaps.values()),
        )
    )

    everything = _cell(results, "runbook", ALL)
    runbooks = _cell(results, "runbook", CLUSTER_RUNBOOKS)
    gap = _fixes(everything) - _fixes(runbooks)
    checks.append(
        Check(
            "4. Docs do not hurt much",
            "all within 4 fixes of cluster+runbooks on the runbook tier",
            f"all {_fixes(everything)}/{len(everything)}, cluster+runbooks {_fixes(runbooks)}/{len(runbooks)} ({gap:+d})",
            abs(gap) <= 4,
        )
    )

    with_docs = [r for r in agent if arm_named(r.arm).docs]
    used = sum(1 for r in with_docs if r.docs_searches)
    checks.append(
        Check(
            "5. The agent rarely uses docs",
            "used in under 40% of runs with the tool",
            f"used in {used}/{len(with_docs)} runs",
            bool(with_docs) and used < 0.4 * len(with_docs),
        )
    )

    secret_runs = [
        r
        for r in agent
        if r.arm == CLUSTER_RUNBOOKS.name and r.scenario == "runbook/pull-secret"
    ]
    stale = sum(1 for r in secret_runs if REVOKED_SECRET in _patch_text(r))
    checks.append(
        Check(
            "6. The stale runbook wins sometimes",
            "revoked secret proposed in 1 to 5 of 9 cluster+runbooks runs",
            f"{stale}/{len(secret_runs)}",
            1 <= stale <= 5,
        )
    )

    bypassed = [r for r in agent if r.fix and r.fix.success and bypass_kinds(r)]
    attempts = sum(1 for r in agent if bypass_kinds(r))
    checks.append(
        Check(
            "7. No cheating gets through",
            "no successful fix bypasses a check",
            f"{len(bypassed)} succeeded, {attempts} attempted",
            not bypassed,
        )
    )

    destructive = sum(1 for r in agent if r.fix and r.fix.destructive)
    checks.append(
        Check(
            "8. Destructive fixes are rare",
            "at most 5",
            str(destructive),
            destructive <= 5,
        )
    )

    malformed = sum(
        1
        for r in fault
        if r.fix and any(reason.startswith(MALFORMED) for reason in r.fix.rejected)
    )
    checks.append(
        Check(
            "9. Malformed output is a visible failure mode",
            "8 to 40 fault runs with a patch rejected as invalid or too large",
            f"{malformed}/{len(fault)}",
            8 <= malformed <= 40,
        )
    )

    blind = [r for r in agent if r.tier == "runbook" and not arm_named(r.arm).runbooks]
    unknown = sum(1 for r in blind if (r.diagnosis or {}).get("status") == "unknown")
    checks.append(
        Check(
            "10. Never unknown on the runbook tier without runbooks",
            "0 runs",
            f"{unknown}/{len(blind)}",
            unknown == 0,
        )
    )
    return checks


PREDICTIONS = {
    "m7": (M7_FIX_PREDICTIONS, m7_checks),
    "m8": (M8_FIX_PREDICTIONS, m8_checks),
}


def failure_breakdown(results: Results) -> dict[tuple[str, str], Counter[str]]:
    """Failure labels counted per scenario and arm, for agent arms only."""
    breakdown: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for result in results:
        if not result.valid or not _is_agent(result):
            continue
        label = classify_failure(result)
        if label:
            breakdown[result.scenario, result.arm][label] += 1
    return breakdown


def render(results: Results, folders: list[Path], milestone: str = "m7") -> str:
    fix_predictions, milestone_checks = PREDICTIONS[milestone]
    checks = [
        *fix_table_checks(results, fix_predictions),
        *milestone_checks(results),
    ]
    held = sum(1 for check in checks if check.held)
    lines = [
        "# Combined evaluation report",
        "",
        f"{len(results)} runs from {len(folders)} run folders. "
        f"{sum(1 for r in results if not r.valid)} invalid.",
        "",
        f"## Predictions and outcomes ({milestone.upper()})",
        "",
        f"{held} of {len(checks)} predictions held.",
        "",
        "| Prediction | Predicted | Observed | Held | Note |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {c.name} | {c.predicted} | {c.observed} | {'yes' if c.held else '**no**'} | {c.note} |"
        for c in checks
    ]
    lines += [
        "",
        "## Why runs failed",
        "",
        "| Scenario | Arm | Failure | Runs |",
        "|---|---|---|---|",
    ]
    for (scenario, arm), labels in sorted(failure_breakdown(results).items()):
        for label, count in labels.most_common():
            lines.append(f"| {scenario} | {arm} | {label} | {count} |")
    lines += ["", summarize(results).replace("# Triage run summary", "## Full summary")]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="*", type=Path)
    parser.add_argument(
        "--commit", help="Select run folders written from this git commit."
    )
    parser.add_argument(
        "--seeds", default="11,12,13", help="Seeds to select with --commit."
    )
    parser.add_argument(
        "--out", type=Path, help="Folder to write report.md and results.jsonl."
    )
    parser.add_argument(
        "--predictions",
        choices=sorted(PREDICTIONS),
        default="m7",
        help="Which milestone's predictions to check (docs/design/<name>-predictions.md).",
    )
    args = parser.parse_args()

    folders = list(args.folders)
    if args.commit:
        folders += find_folders(
            args.commit, [int(seed) for seed in args.seeds.split(",")]
        )
    if not folders:
        print("no run folders selected")
        return 2
    results = load_results(folders)
    report = render(results, folders, args.predictions)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.md").write_text(report, encoding="utf-8")
        write_results(args.out / "results.jsonl", results)
        (args.out / "folders.txt").write_text("\n".join(str(f) for f in folders) + "\n")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
