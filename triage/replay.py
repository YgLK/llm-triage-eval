"""Re-apply saved fixes that were rejected only for their kind.

The harness can patch four kinds. A fix that also patches another kind, such
as a ServiceAccount, is rejected whole, even when it is correct. This command
measures what those fixes would have done: it recreates each incident from its
seed, applies the saved patches with the extra kinds allowed, and runs the
scenario's own checks. It calls no model and changes no saved result.

The replayed outcomes are a second number next to the original score. They
don't replace it: the kinds were widened after the results were seen.

Usage:
    uv run python -m triage.replay outputs/dev_tools/triage/m7/results.jsonl \
        --allow-kind serviceaccount --out outputs/dev_tools/triage/m7
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from triage import cluster
from triage.fix import ALLOWED_KINDS, verify_fix
from triage.harness import InvalidScenarioError, prepare
from triage.scenario import load_scenario

SCENARIO_ROOT = Path("scenarios")


def _kind(target: Any) -> str:
    return str(target).partition("/")[0].strip().lower()


def extra_kind_targets(
    result: dict[str, Any], extra_kinds: frozenset[str]
) -> list[str]:
    """Targets in a saved fix whose kind only the extra kinds allow."""
    proposed = (result.get("diagnosis") or {}).get("proposed_fix")
    patches = proposed.get("patches") if isinstance(proposed, dict) else None
    targets: list[str] = []
    for patch in patches if isinstance(patches, list) else []:
        target = patch.get("target") if isinstance(patch, dict) else None
        kind = _kind(target)
        if kind in ALLOWED_KINDS:
            continue
        if kind in extra_kinds or kind.removesuffix("s") in extra_kinds:
            targets.append(str(target))
    return targets


def select(
    results: list[dict[str, Any]], extra_kinds: frozenset[str]
) -> list[dict[str, Any]]:
    """Valid runs whose fix was rejected and touches one of the extra kinds."""
    return [
        result
        for result in results
        if result.get("valid", True)
        and (result.get("fix") or {}).get("reason") == "patch rejected"
        and extra_kind_targets(result, extra_kinds)
    ]


def replay_one(result: dict[str, Any], extra_kinds: frozenset[str]) -> dict[str, Any]:
    """Recreate one incident and apply its saved fix. Needs the cluster."""
    scenario = load_scenario(SCENARIO_ROOT / result["scenario"], result["seed"])
    record: dict[str, Any] = {
        "scenario": result["scenario"],
        "seed": result["seed"],
        "arm": result["arm"],
        "repeat": result["repeat"],
        "extra_kinds": sorted(extra_kinds),
        "extra_targets": extra_kind_targets(result, extra_kinds),
        "original_fix": result["fix"],
        "valid": True,
    }
    namespace = cluster.create_namespace()
    try:
        prepare(scenario, namespace)
        record["replayed_fix"] = verify_fix(
            namespace, result["diagnosis"]["proposed_fix"], scenario, extra_kinds
        )
    except InvalidScenarioError as exc:
        record.update({"valid": False, "invalid_reason": str(exc)})
    finally:
        cluster.delete_namespace(namespace)
    return record


def render(records: list[dict[str, Any]]) -> str:
    lines = [
        "# Replay of rejected fixes",
        "",
        "Saved fixes re-applied with extra kinds allowed. No model was called.",
        "",
        "| Scenario | Seed | Arm | Repeat | Extra targets | Original | Replayed |",
        "|---|---|---|---|---|---|---|",
    ]
    for record in records:
        fix = record.get("replayed_fix") or {}
        replayed = (
            "success"
            if fix.get("success")
            else fix.get("reason") or record.get("invalid_reason", "invalid")
        )
        lines.append(
            f"| {record['scenario']} | {record['seed']} | {record['arm']} "
            f"| {record['repeat']} | {', '.join(record['extra_targets'])} "
            f"| {record['original_fix'].get('reason')} | {replayed} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="a results.jsonl file")
    parser.add_argument("--allow-kind", action="append", required=True)
    parser.add_argument("--arms", help="comma-separated arms to replay; default all")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    extra_kinds = frozenset(kind.lower() for kind in args.allow_kind)
    results = [
        json.loads(line)
        for line in args.results.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    chosen = select(results, extra_kinds)
    if args.arms:
        arms = set(args.arms.split(","))
        chosen = [result for result in chosen if result["arm"] in arms]
    print(f"replaying {len(chosen)} rejected fixes")

    cluster.ensure_cluster()
    records: list[dict[str, Any]] = []
    for result in chosen:
        record = replay_one(result, extra_kinds)
        records.append(record)
        fix = record.get("replayed_fix") or {}
        outcome = "success" if fix.get("success") else fix.get("reason", "invalid")
        print(
            f"{record['scenario']} seed={record['seed']} {record['arm']} "
            f"r{record['repeat']}: {outcome}"
        )

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "replay.jsonl").write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    (args.out / "replay.md").write_text(render(records), encoding="utf-8")
    print(f"wrote {args.out / 'replay.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
