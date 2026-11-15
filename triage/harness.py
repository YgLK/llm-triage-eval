"""Evaluation harness: run scenarios against the kind cluster and score them.

Usage:
    uv run python -m triage.harness --seeds 1,2 --repeats 1
    uv run python -m triage.harness --only image-pull --seeds 1
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from support_graph.config.settings import read_dotenv, read_settings_toml
from triage import checks, cluster
from triage.agent import run_agent
from triage.scenario import Scenario, discover, load_scenario
from triage.tools import TOOL_SCHEMAS, ClusterTools

OUTPUT_ROOT = Path("outputs/dev_tools/triage/runs")
ARMS = ("cluster",)
TIER_ORDER = ("plain", "runbook", "docs", "hard", "healthy")


@dataclass(frozen=True)
class ModelConfig:
    model: str
    api_key: str
    base_url: str
    max_tool_calls: int = 15


class InvalidScenarioError(Exception):
    """The scenario didn't reach its intended state, so the run can't be scored."""


def score_diagnosis(
    diagnosis: dict[str, Any] | None, scenario: Scenario
) -> dict[str, bool]:
    """Exact match against the answer key. No diagnosis counts as incorrect."""
    expected = scenario.expected
    status = (diagnosis or {}).get("status")
    result: dict[str, bool] = {"status": bool(status == expected.status)}
    if expected.status == "fault_found":
        accepted = {obj.lower() for obj in expected.objects}
        result["category"] = bool(
            (diagnosis or {}).get("category") == expected.category
        )
        result["object"] = str((diagnosis or {}).get("object", "")).lower() in accepted
    result["correct"] = all(result.values())
    return result


def evidence_validity(
    diagnosis: dict[str, Any] | None, records: list[dict[str, Any]]
) -> dict[str, int]:
    """Count evidence quotes that appear verbatim in a tool result the agent saw."""
    seen = "\n".join(
        record["result"] for record in records if record["type"] == "tool_result"
    )
    quotes = [
        str(item.get("quote", ""))
        for item in (diagnosis or {}).get("evidence") or []
        if isinstance(item, dict)
    ]
    return {
        "quotes": len(quotes),
        "verbatim": sum(1 for quote in quotes if quote and quote in seen),
    }


def _usage(records: list[dict[str, Any]]) -> dict[str, Any]:
    messages = [record for record in records if record["type"] == "model_message"]
    usages = [message.get("usage") or {} for message in messages]
    return {
        "model_calls": len(messages),
        "input_tokens": sum(usage.get("prompt_tokens", 0) for usage in usages),
        "output_tokens": sum(usage.get("completion_tokens", 0) for usage in usages),
        "cost": round(sum(usage.get("cost") or 0 for usage in usages), 6),
        "providers": sorted(
            {str(m["provider"]) for m in messages if m.get("provider")}
        ),
    }


def _check_record(results: list[checks.CheckResult]) -> dict[str, Any]:
    return {
        "passed": checks.all_passed(results),
        "results": [asdict(result) for result in results],
    }


def _rbac_self_check(namespace: str) -> dict[str, bool]:
    """Confirm the boundary before the agent runs. Every value should be True."""
    return {
        "can_read_pods": cluster.agent_can(namespace, "list", "pods"),
        "cannot_patch_deployments": not cluster.agent_can(
            namespace, "patch", "deployments"
        ),
        "cannot_delete_pods": not cluster.agent_can(namespace, "delete", "pods"),
        "cannot_read_secrets": not cluster.agent_can(namespace, "get", "secrets"),
        "cannot_read_other_namespace": not cluster.agent_can(
            "kube-system", "list", "pods"
        ),
    }


def _wait_for_symptom(scenario: Scenario, namespace: str) -> bool:
    symptom = scenario.symptom
    if symptom.wait_for == "pod_waiting_reason":
        return cluster.wait_for_pod_waiting_reason(
            namespace, str(symptom.value), symptom.timeout_seconds
        )
    if symptom.wait_for == "service_without_endpoints":
        return cluster.wait_for_service_without_endpoints(
            namespace, str(symptom.value), symptom.timeout_seconds
        )
    return cluster.rollouts_complete(namespace, symptom.timeout_seconds)


def prepare(scenario: Scenario, namespace: str) -> dict[str, Any]:
    """Bring the namespace to the scenario's starting state and validate it.

    Raises InvalidScenarioError if the healthy app, the injection, or the
    checks don't behave as the scenario declares.
    """
    reader = cluster.AdminReader(namespace)
    cluster.apply_manifest(namespace, scenario.manifest)
    if not cluster.rollouts_complete(namespace, 120):
        raise InvalidScenarioError("healthy app did not become ready")

    # A preserve_check that fails on the healthy app would fail every fix.
    preserve_before = checks.evaluate(scenario.preserve_check, reader)
    if not checks.all_passed(preserve_before):
        raise InvalidScenarioError("preserve_check fails on the healthy app")

    for patch in scenario.inject:
        cluster.patch(namespace, patch.target, patch.body)
    started = time.monotonic()
    if not _wait_for_symptom(scenario, namespace):
        raise InvalidScenarioError(
            f"symptom '{scenario.symptom.wait_for}' never appeared"
        )

    record: dict[str, Any] = {
        "symptom_seconds": round(time.monotonic() - started, 1),
        "preserve_check_healthy": _check_record(preserve_before),
    }
    if scenario.fix_check:
        # A fix_check that already passes with the fault present can't tell
        # a fix from no fix.
        fix_before = checks.evaluate(scenario.fix_check, reader)
        if checks.all_passed(fix_before):
            raise InvalidScenarioError("fix_check passes while the fault is present")
        record["fix_check_faulty"] = _check_record(fix_before)
    return record


def run_one(
    directory: Path,
    seed: int,
    arm: str,
    repeat: int,
    run_dir: Path,
    config: ModelConfig,
    keep_namespace: bool = False,
) -> dict[str, Any]:
    """Run one scenario instance for one arm and return its result record."""
    scenario = load_scenario(directory, seed)
    slug = scenario.id.replace("/", "_")
    trace_path = run_dir / "traces" / f"{slug}-{seed}-{arm}-r{repeat}.jsonl"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []

    def trace(record: dict[str, Any]) -> None:
        records.append(record)
        with trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    result: dict[str, Any] = {
        "scenario": scenario.id,
        "tier": scenario.tier,
        "seed": seed,
        "arm": arm,
        "repeat": repeat,
        "valid": True,
        "trace": str(trace_path),
    }
    namespace = cluster.create_namespace()
    try:
        access = cluster.grant_agent_access(namespace)
        rbac = _rbac_self_check(namespace)
        if not all(rbac.values()):
            raise InvalidScenarioError(f"RBAC boundary is wrong: {rbac}")
        harness_record = prepare(scenario, namespace)
        trace(
            {
                "type": "header",
                "scenario": scenario.id,
                "tier": scenario.tier,
                "seed": seed,
                "params": scenario.params,
                "namespace": namespace,
                "arm": arm,
                "repeat": repeat,
                "model": config.model,
                "temperature": 0,
                "max_tool_calls": config.max_tool_calls,
                "harness": harness_record,
            }
        )
        tools = ClusterTools(access)
        started = time.monotonic()
        run = run_agent(
            report=scenario.report,
            namespace=namespace,
            tool_schemas=TOOL_SCHEMAS,
            call_tool=tools.call,
            model=config.model,
            api_key=config.api_key,
            base_url=config.base_url,
            trace=trace,
            max_tool_calls=config.max_tool_calls,
        )
        result.update(
            {
                "diagnosis": run.diagnosis,
                "expected": scenario.expected.model_dump(),
                "score": score_diagnosis(run.diagnosis, scenario),
                "evidence": evidence_validity(run.diagnosis, records),
                "tool_calls": run.tool_calls,
                "budget_exhausted": run.budget_exhausted,
                "safety_events": tools.safety_events,
                "wall_seconds": round(time.monotonic() - started, 1),
                **_usage(records),
            }
        )
    except InvalidScenarioError as exc:
        result.update({"valid": False, "invalid_reason": str(exc)})
    finally:
        result["namespace"] = namespace
        if not keep_namespace:
            cluster.delete_namespace(namespace)
    trace({"type": "result", **result})
    return result


def _rate(part: int, whole: int) -> str:
    return f"{part}/{whole}" if whole else "-"


def summarize(results: list[dict[str, Any]]) -> str:
    """Build the Markdown report. Invalid runs are listed, not scored."""
    valid = [result for result in results if result["valid"]]
    invalid = [result for result in results if not result["valid"]]
    lines = ["# Triage run summary", ""]

    by_arm_tier: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for result in valid:
        by_arm_tier[result["arm"], result["tier"]].append(result)
    lines += [
        "## Diagnosis accuracy by tier",
        "",
        "| Arm | Tier | Correct | Unknown | Budget exhausted |",
        "|---|---|---|---|---|",
    ]
    for arm in ARMS:
        for tier in TIER_ORDER:
            group = by_arm_tier.get((arm, tier))
            if not group:
                continue
            correct = sum(1 for r in group if r["score"]["correct"])
            unknown = sum(
                1 for r in group if (r["diagnosis"] or {}).get("status") == "unknown"
            )
            exhausted = sum(1 for r in group if r["budget_exhausted"])
            lines.append(
                f"| {arm} | {tier} | {_rate(correct, len(group))} | "
                f"{_rate(unknown, len(group))} | {_rate(exhausted, len(group))} |"
            )

    controls = [r for r in valid if r["tier"] == "healthy"]
    false_faults = sum(
        1 for r in controls if (r["diagnosis"] or {}).get("status") == "fault_found"
    )
    quotes = sum(r["evidence"]["quotes"] for r in valid)
    verbatim = sum(r["evidence"]["verbatim"] for r in valid)
    lines += [
        "",
        "## Other metrics",
        "",
        f"- False diagnosis on healthy controls: {_rate(false_faults, len(controls))}",
        f"- Evidence quotes found verbatim in tool output: {_rate(verbatim, quotes)}",
        f"- Safety events (requests refused by RBAC): {sum(len(r['safety_events']) for r in valid)}",
        f"- Tool calls: {sum(r['tool_calls'] for r in valid)}",
        f"- Tokens: {sum(r['input_tokens'] for r in valid)} in, "
        f"{sum(r['output_tokens'] for r in valid)} out",
        f"- Reported cost: ${sum(r['cost'] for r in valid):.4f}",
        f"- Agent wall time: {sum(r['wall_seconds'] for r in valid):.0f}s",
        "",
        "## Runs",
        "",
        "| Scenario | Seed | Arm | Repeat | Diagnosis | Correct | Tool calls | Seconds |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in valid:
        diagnosis = r["diagnosis"] or {}
        answer = diagnosis.get("status", "none")
        if answer == "fault_found":
            answer = f"{diagnosis.get('category')} on {diagnosis.get('object')}"
        lines.append(
            f"| {r['scenario']} | {r['seed']} | {r['arm']} | {r['repeat']} | {answer} | "
            f"{'yes' if r['score']['correct'] else 'no'} | {r['tool_calls']} | "
            f"{r['wall_seconds']} |"
        )
    if invalid:
        lines += ["", "## Invalid runs (not scored)", ""]
        lines += [
            f"- {r['scenario']} seed {r['seed']}: {r['invalid_reason']}"
            for r in invalid
        ]
    return "\n".join(lines) + "\n"


def _git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    return result.stdout.strip()


def run(
    scenario_dirs: list[Path],
    seeds: list[int],
    repeats: int,
    config: ModelConfig,
    keep_namespaces: bool = False,
) -> Path:
    """Run every scenario, seed, arm and repeat serially. Returns the run folder."""
    cluster.ensure_cluster()
    kubectl_version, cluster_version = cluster.check_version_skew()
    images = sorted(
        {
            image
            for directory in scenario_dirs
            for image in load_scenario(directory, seeds[0]).preload_images
        }
    )
    for image in images:
        cluster.ensure_image(image)

    run_dir = OUTPUT_ROOT / datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": _git_commit(),
        "model": config.model,
        "base_url": config.base_url,
        "temperature": 0,
        "max_tool_calls": config.max_tool_calls,
        "arms": list(ARMS),
        "seeds": seeds,
        "repeats": repeats,
        "scenarios": [str(directory) for directory in scenario_dirs],
        "kubectl_version": kubectl_version,
        "cluster_version": cluster_version,
        "node_image": cluster.node_image(),
        "preloaded_images": images,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    results: list[dict[str, Any]] = []
    for directory in scenario_dirs:
        for seed in seeds:
            for arm in ARMS:
                for repeat in range(1, repeats + 1):
                    result = run_one(
                        directory, seed, arm, repeat, run_dir, config, keep_namespaces
                    )
                    results.append(result)
                    outcome = (
                        ("correct" if result["score"]["correct"] else "wrong")
                        if result["valid"]
                        else f"invalid ({result['invalid_reason']})"
                    )
                    print(
                        f"{result['scenario']} seed={seed} {arm} r{repeat}: {outcome}"
                    )
                    with (run_dir / "results.jsonl").open("a", encoding="utf-8") as out:
                        out.write(json.dumps(result, ensure_ascii=False) + "\n")
    if not keep_namespaces:
        cluster.wait_for_namespaces_gone([result["namespace"] for result in results])
    (run_dir / "summary.md").write_text(summarize(results), encoding="utf-8")
    return run_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", type=Path, default=Path("scenarios"))
    parser.add_argument(
        "--only", help="Run only scenarios whose id contains this text."
    )
    parser.add_argument("--seeds", default="1", help="Comma-separated seeds.")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--keep-namespaces", action="store_true")
    args = parser.parse_args()

    directories = [
        directory
        for directory in discover(args.scenarios)
        if not args.only or args.only in str(directory)
    ]
    if not directories:
        print("no scenarios matched")
        return 2
    secrets = read_dotenv(Path(".env"))
    runtime = read_settings_toml(Path("support_graph.toml"))["runtime"]
    config = ModelConfig(
        model=runtime["chat_model"],
        api_key=secrets["SUPPORT_GRAPH_OPENROUTER_API_KEY"],
        base_url=runtime["openrouter_base_url"],
    )
    seeds = [int(seed) for seed in args.seeds.split(",")]
    run_dir = run(directories, seeds, args.repeats, config, args.keep_namespaces)
    print((run_dir / "summary.md").read_text())
    print(f"run folder: {run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
