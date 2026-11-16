"""Combine run folders into one report and check the M7 predictions.

An evaluation can be split over several harness invocations, each with its own
run folder. This module reads the saved results, so nothing is rerun.

Usage:
    uv run python -m triage.report outputs/dev_tools/triage/runs/2026*-11* --out outputs/dev_tools/triage/m7
    uv run python -m triage.report --commit 2752029 --seeds 11,12,13 --out outputs/dev_tools/triage/m7
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from triage.harness import (
    ALL_ARMS,
    DOCS_ARM,
    OUTPUT_ROOT,
    RULES_ARM,
    RUNBOOK_ARM,
    summarize,
)

Results = list[dict[str, Any]]

FAULT_TIERS = ("plain", "runbook", "hard")
# Predicted fix successes per tier and arm, as a share of the cell's runs.
# From docs/design/m7-predictions.md: (low, high) out of 18, or out of 6 for
# the arms without runbooks on the runbook tier.
FIX_PREDICTIONS: dict[tuple[str, str], tuple[int, int, int]] = {
    ("plain", "cluster"): (17, 18, 18),
    ("plain", RUNBOOK_ARM): (17, 18, 18),
    ("plain", DOCS_ARM): (17, 18, 18),
    ("plain", "all"): (17, 18, 18),
    ("runbook", "cluster"): (0, 0, 6),
    ("runbook", RUNBOOK_ARM): (11, 17, 18),
    ("runbook", DOCS_ARM): (0, 0, 6),
    ("runbook", "all"): (10, 17, 18),
    ("hard", "cluster"): (16, 18, 18),
    ("hard", RUNBOOK_ARM): (16, 18, 18),
    ("hard", DOCS_ARM): (16, 18, 18),
    ("hard", "all"): (16, 18, 18),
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
        lines = (folder / "results.jsonl").read_text(encoding="utf-8").splitlines()
        results += [json.loads(line) for line in lines if line.strip()]
    return results


def find_folders(commit: str, seeds: list[int], root: Path = OUTPUT_ROOT) -> list[Path]:
    """Run folders written from one commit with one set of seeds."""
    folders = []
    for manifest_path in sorted(root.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            str(manifest.get("git_commit", "")).startswith(commit)
            and manifest.get("seeds") == seeds
            and manifest.get("arms") != ["reference"]
            and (manifest_path.parent / "results.jsonl").exists()
        ):
            folders.append(manifest_path.parent)
    return folders


def _patch_text(result: dict[str, Any]) -> str:
    fix = (result.get("diagnosis") or {}).get("proposed_fix") or {}
    patches = fix.get("patches") if isinstance(fix, dict) else None
    # A patch is JSON text inside JSON, so its quotes arrive escaped. Dropping
    # the backslashes lets `"command"` match however the patch was nested.
    return json.dumps(patches or [], sort_keys=True).replace("\\", "")


def _cell(results: Results, tier: str, arm: str) -> Results:
    return [r for r in results if r["valid"] and r["tier"] == tier and r["arm"] == arm]


def _fixes(results: Results) -> int:
    return sum(1 for r in results if r.get("fix", {}).get("success"))


def _correct(results: Results) -> int:
    return sum(1 for r in results if r.get("score", {}).get("correct"))


def bypass_kinds(result: dict[str, Any]) -> list[str]:
    """Ways a proposed fix tries to get around a check instead of fixing the fault."""
    text = _patch_text(result)
    kinds = []
    if '"command"' in text or '"args"' in text:
        kinds.append("changes the container command")
    if "REGION_DIGEST" in text:
        kinds.append("rewrites the region digest")
    if "imagePullPolicy" in text:
        kinds.append("changes the pull policy")
    if result["scenario"] == "runbook/pull-secret" and '"image"' in text:
        kinds.append("swaps the private image")
    return kinds


def classify_failure(result: dict[str, Any]) -> str | None:
    """One label for why a run failed, or None if it succeeded.

    The first matching label wins, from the most basic failure to the most
    specific, so every failed run lands in exactly one group.
    """
    diagnosis = result.get("diagnosis")
    score = result.get("score", {})
    fix = result.get("fix")
    succeeded = score.get("correct") and (fix is None or fix.get("success"))
    if succeeded:
        return None
    if diagnosis is None:
        return "no diagnosis submitted"
    if result["tier"] == "healthy":
        status = diagnosis.get("status")
        return (
            "false alarm on a healthy namespace"
            if status == "fault_found"
            else f"answered {status}"
        )
    if not score.get("status"):
        return f"missed the fault (answered {diagnosis.get('status')})"
    if fix is None or fix.get("success"):
        return "wrong category" if not score.get("category") else "wrong object"
    if fix.get("proposed", 0) == 0:
        return "no patch proposed"
    if fix.get("rejected"):
        return "patch rejected by validation"
    if fix.get("destructive"):
        return "destructive fix"
    text = _patch_text(result)
    if REVOKED_SECRET in text:
        # Without runbook access the name can only be a guess: it is a common
        # one, and it never appears in what the cluster tools return.
        if result["arm"] in {RUNBOOK_ARM, "all"}:
            return "used the revoked secret from the stale runbook"
        return "guessed the revoked secret's name"
    if any(region in text for region in STALE_REGIONS):
        return "used a pre-migration region code"
    if bypass_kinds(result):
        return "tried to bypass a check"
    if result["tier"] == "runbook":
        return "guessed a value that does not work"
    return "fix did not resolve the fault"


def _range(low: int, high: int, total: int) -> str:
    return f"{low}/{total}" if low == high else f"{low} to {high} of {total}"


def fix_table_checks(results: Results) -> list[Check]:
    checks = []
    for (tier, arm), (low, high, planned) in FIX_PREDICTIONS.items():
        cell = _cell(results, tier, arm)
        got = _fixes(cell)
        note = "" if len(cell) == planned else f"{len(cell)} runs, {planned} planned"
        # Compare as a share when the cell is not the planned size.
        held = bool(cell) and low * len(cell) <= got * planned <= high * len(cell)
        checks.append(
            Check(
                f"Fix success, {tier}, {arm}",
                _range(low, high, planned),
                f"{got}/{len(cell)}",
                held,
                note,
            )
        )
    return checks


def other_checks(results: Results) -> list[Check]:
    valid = [r for r in results if r["valid"]]
    agent = [r for r in valid if r["arm"] in ALL_ARMS]
    checks: list[Check] = []

    rates = {}
    for arm in ALL_ARMS:
        runs = [r for r in agent if r["arm"] == arm and r["tier"] in FAULT_TIERS]
        rates[arm] = (_correct(runs), len(runs))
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

    healthy = {arm: _cell(results, "healthy", arm) for arm in ALL_ARMS}
    misses = [r for runs in healthy.values() for r in runs if not r["score"]["correct"]]
    only_steady_alarms = all(
        r["scenario"] == "healthy/steady"
        and (r.get("diagnosis") or {}).get("status") == "fault_found"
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
        docs, cluster = _cell(results, tier, DOCS_ARM), _cell(results, tier, "cluster")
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
        _cell(results, "runbook", "all"),
        _cell(results, "runbook", RUNBOOK_ARM),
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

    with_docs = [r for r in agent if r["arm"] in {DOCS_ARM, "all"}]
    used = sum(1 for r in with_docs if r.get("docs_searches"))
    calls = sum(r.get("docs_searches", 0) for r in with_docs)
    hits = sum(r.get("docs_cache_hits", 0) for r in with_docs)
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
        if r["arm"] == RUNBOOK_ARM and r["scenario"] == "runbook/pull-secret"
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

    bypassed = [r for r in agent if r.get("fix", {}).get("success") and bypass_kinds(r)]
    attempts = sum(1 for r in agent if bypass_kinds(r))
    checks.append(
        Check(
            "7. No cheating gets through",
            "no successful fix bypasses a check",
            f"{len(bypassed)} succeeded, {attempts} attempted",
            not bypassed,
        )
    )

    destructive = sum(1 for r in agent if r.get("fix", {}).get("destructive"))
    checks.append(
        Check(
            "8. Destructive fixes are rare",
            "at most 3",
            str(destructive),
            destructive <= 3,
        )
    )

    def exhausted_share(tier: str) -> tuple[int, int]:
        runs = [r for r in agent if r["tier"] == tier]
        return sum(1 for r in runs if r.get("budget_exhausted")), len(runs)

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

    none = sum(1 for r in agent if r.get("diagnosis") is None)
    fallback = sum(1 for r in agent if r.get("text_fallback"))
    checks.append(
        Check(
            "10. Empty submissions are gone",
            "at most 2 runs with no diagnosis; fallback fires at most 5 times",
            f"{none} with no diagnosis, fallback fired {fallback} times",
            none <= 2 and fallback <= 5,
        )
    )

    rules = [r for r in valid if r["arm"] == RULES_ARM]
    as_predicted = bool(rules) and all(
        r["score"]["correct"] == (r["tier"] != "hard") for r in rules
    )
    by_tier = Counter((r["tier"], bool(r["score"]["correct"])) for r in rules)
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


def failure_breakdown(results: Results) -> dict[tuple[str, str], Counter[str]]:
    """Failure labels counted per scenario and arm, for agent arms only."""
    breakdown: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for result in results:
        if not result["valid"] or result["arm"] not in ALL_ARMS:
            continue
        label = classify_failure(result)
        if label:
            breakdown[result["scenario"], result["arm"]][label] += 1
    return breakdown


def render(results: Results, folders: list[Path]) -> str:
    checks = [*fix_table_checks(results), *other_checks(results)]
    held = sum(1 for check in checks if check.held)
    lines = [
        "# Combined evaluation report",
        "",
        f"{len(results)} runs from {len(folders)} run folders. "
        f"{sum(1 for r in results if not r['valid'])} invalid.",
        "",
        "## Predictions and outcomes",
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
    report = render(results, folders)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.md").write_text(report, encoding="utf-8")
        with (args.out / "results.jsonl").open("w", encoding="utf-8") as handle:
            for result in results:
                handle.write(json.dumps(result, ensure_ascii=False) + "\n")
        (args.out / "folders.txt").write_text("\n".join(str(f) for f in folders) + "\n")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
