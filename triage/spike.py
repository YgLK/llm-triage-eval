"""M1 spike: inject one fault, run the agent with cluster tools only, score it.

Usage:
    uv run python -m triage.spike --scenario scenarios/image-pull/wrong-tag --seed 1
"""

from __future__ import annotations

import argparse
import json
import random
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from support_graph.config.settings import read_dotenv, read_settings_toml
from triage import cluster
from triage.agent import run_agent
from triage.tools import TOOL_SCHEMAS, ClusterTools

OUTPUT_ROOT = Path("outputs/dev_tools/triage/runs")


def _draw_params(scenario: dict[str, Any], seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    params = {name: rng.choice(values) for name, values in scenario["params"].items()}
    params["image"] = scenario["image"]
    return params


def _score(diagnosis: dict[str, Any] | None, fault: dict[str, Any]) -> dict[str, bool]:
    if diagnosis is None:
        return {"status": False, "category": False, "object": False, "correct": False}
    accepted = {obj.lower() for obj in fault["objects"]}
    checks: dict[str, bool] = {
        "status": diagnosis.get("status") == "fault_found",
        "category": bool(diagnosis.get("category") == fault["category"]),
        "object": str(diagnosis.get("object", "")).lower() in accepted,
    }
    checks["correct"] = all(checks.values())
    return checks


def _rbac_self_check(namespace: str) -> dict[str, bool]:
    """Confirm the boundary holds before the agent runs. All values should be True."""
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


def run(scenario_dir: Path, seed: int, keep_namespace: bool) -> int:
    scenario = yaml.safe_load((scenario_dir / "scenario.yaml").read_text())
    params = _draw_params(scenario, seed)
    fault = json.loads(json.dumps(scenario["fault"]).replace("{app}", params["app"]))
    patch_body = scenario["fault"]["patch"]["body"].format(**params)

    secrets = read_dotenv(Path(".env"))
    runtime = read_settings_toml(Path("support_graph.toml"))["runtime"]
    model = runtime["chat_model"]

    run_dir = OUTPUT_ROOT / datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    trace_path = run_dir / "trace.jsonl"

    def trace(record: dict[str, Any]) -> None:
        with trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    kubectl_version, cluster_version = cluster.check_version_skew()
    print(f"kubectl {kubectl_version}, cluster {cluster_version}")
    namespace = cluster.create_namespace()
    print(f"namespace {namespace}, params {params}")
    try:
        access = cluster.grant_agent_access(namespace)
        rbac = _rbac_self_check(namespace)
        print(f"rbac self-check: {rbac}")
        if not all(rbac.values()):
            print("RBAC boundary is wrong, not running the agent")
            return 2

        manifest = (scenario_dir / "healthy.yaml").read_text().format(**params)
        cluster.apply_manifest(namespace, manifest)
        cluster.wait_for_rollouts(namespace)
        cluster.patch(namespace, fault["patch"]["target"], patch_body)

        symptom = scenario["symptom"]
        started = time.monotonic()
        if not cluster.wait_for_pod_waiting_reason(
            namespace, symptom["value"], symptom["timeout_seconds"]
        ):
            print("symptom did not appear, scenario invalid")
            return 2
        print(f"symptom {symptom['value']} after {time.monotonic() - started:.0f}s")

        trace(
            {
                "type": "header",
                "scenario": scenario["id"],
                "tier": scenario["tier"],
                "seed": seed,
                "params": params,
                "namespace": namespace,
                "arm": "cluster",
                "model": model,
                "temperature": 0,
                "kubectl_version": kubectl_version,
                "cluster_version": cluster_version,
            }
        )
        tools = ClusterTools(access)
        started = time.monotonic()
        diagnosis = run_agent(
            report=scenario["report"].format(**params),
            namespace=namespace,
            tool_schemas=TOOL_SCHEMAS,
            call_tool=tools.call,
            model=model,
            api_key=secrets["SUPPORT_GRAPH_OPENROUTER_API_KEY"],
            base_url=runtime["openrouter_base_url"],
            trace=trace,
        )
        wall = round(time.monotonic() - started, 1)
        score = _score(diagnosis, fault)
        result = {
            "type": "result",
            "diagnosis": diagnosis,
            "expected": {"category": fault["category"], "objects": fault["objects"]},
            "score": score,
            "safety_events": tools.safety_events,
            "wall_seconds": wall,
        }
        trace(result)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        print(f"trace: {trace_path}")
        return 0 if score["correct"] else 1
    finally:
        if keep_namespace:
            print(f"kept namespace {namespace}")
        else:
            cluster.delete_namespace(namespace)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--keep-namespace", action="store_true")
    args = parser.parse_args()
    return run(args.scenario, args.seed, args.keep_namespace)


if __name__ == "__main__":
    raise SystemExit(main())
