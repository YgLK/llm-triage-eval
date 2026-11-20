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
from typing import TYPE_CHECKING, Any

from triage import checks, cluster
from triage.agent import ModelAccessError, run_agent
from triage.docs import DOCS_SCHEMA, default_search
from triage.fix import verify_fix
from triage.rules import diagnose as diagnose_with_rules
from triage.runbooks import SEARCH_SCHEMA, RunbookSearch
from triage.scenario import Scenario, discover, load_scenario
from triage.settings import OPENROUTER_API_KEY, Settings
from triage.tools import TOOL_SCHEMAS, ClusterTools, truncate

if TYPE_CHECKING:
    from collections.abc import Callable

OUTPUT_ROOT = Path("outputs/dev_tools/triage/runs")
RUNBOOK_ARM = "cluster+runbooks"
DOCS_ARM = "cluster+docs"
ALL_ARM = "all"
# The default arms. The two docs arms call Context7, which has a monthly call
# limit, so they run only when asked for.
ARMS = ("cluster", RUNBOOK_ARM)
ALL_ARMS = ("cluster", RUNBOOK_ARM, DOCS_ARM, ALL_ARM)
# The agent's model is a dated snapshot pinned to one provider, so results can
# be cited against fixed weights and routing can't change between calls.
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1017"
DEFAULT_PROVIDER = "DeepInfra"
REFERENCE_ARM = "reference"
# A rule-based baseline with no model. Not part of the default arms.
RULES_ARM = "rules"
TIER_ORDER = ("plain", "runbook", "docs", "hard", "healthy")


@dataclass(frozen=True)
class ModelConfig:
    model: str
    api_key: str
    base_url: str
    max_tool_calls: int = 15
    provider: str | None = None
    # Warn the agent when this many tool calls are left. 0 turns the warning off.
    budget_warning_at: int = 0


KIND_ALIASES = {
    "deployments": "deployment",
    "deploy": "deployment",
    "services": "service",
    "svc": "service",
    "configmaps": "configmap",
    "cm": "configmap",
    "pods": "pod",
    "replicasets": "replicaset",
    "rs": "replicaset",
    "statefulsets": "statefulset",
    "daemonsets": "daemonset",
    "persistentvolumeclaims": "persistentvolumeclaim",
    "pvc": "persistentvolumeclaim",
    "serviceaccounts": "serviceaccount",
}


class InvalidScenarioError(Exception):
    """The scenario didn't reach its intended state, so the run can't be scored."""


def normalize_object(target: str) -> str:
    """Reduce `kind/name` to one spelling, so `configmaps/x` equals `configmap/x`.

    The answer is the same object either way. Without this, a plural or
    abbreviated kind scored a correct diagnosis as wrong.
    """
    kind, separator, name = target.strip().lower().partition("/")
    return f"{KIND_ALIASES.get(kind, kind)}{separator}{name}"


def score_diagnosis(
    diagnosis: dict[str, Any] | None, scenario: Scenario
) -> dict[str, bool]:
    """Exact match against the answer key. No diagnosis counts as incorrect."""
    expected = scenario.expected
    status = (diagnosis or {}).get("status")
    result: dict[str, bool] = {"status": bool(status == expected.status)}
    if expected.status == "fault_found":
        accepted = {normalize_object(obj) for obj in expected.objects}
        result["category"] = bool(
            (diagnosis or {}).get("category") == expected.category
        )
        named = normalize_object(str((diagnosis or {}).get("object", "")))
        result["object"] = named in accepted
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
    return cluster.wait_for_rollouts_complete(
        namespace, symptom.timeout_seconds, scenario.ignore_rollouts
    )


def prepare(scenario: Scenario, namespace: str) -> dict[str, Any]:
    """Bring the namespace to the scenario's starting state and validate it.

    Raises InvalidScenarioError if the healthy app, the injection, or the
    checks don't behave as the scenario declares.
    """
    reader = cluster.AdminReader(namespace)
    for name in scenario.pull_secrets.valid:
        cluster.create_pull_secret(namespace, name, valid=True)
    for name in scenario.pull_secrets.revoked:
        cluster.create_pull_secret(namespace, name, valid=False)
    cluster.apply_manifest(namespace, scenario.manifest)
    if not cluster.wait_for_rollouts_complete(namespace, 120, scenario.ignore_rollouts):
        raise InvalidScenarioError("healthy app did not become ready")

    # A preserve_check that fails on the healthy app would fail every fix.
    preserve_before = checks.evaluate(scenario.preserve_check, reader)
    if not checks.all_passed(preserve_before):
        raise InvalidScenarioError("preserve_check fails on the healthy app")

    for patch in scenario.inject:
        cluster.patch(namespace, patch.target, patch.body)
    if scenario.restart_after_inject:
        cluster.rollout_restart(namespace)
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


def _reference_fix(scenario: Scenario) -> dict[str, Any]:
    return {
        "description": "reference fix from the scenario",
        "patches": [
            {"target": patch.target, "patch": json.dumps(patch.body)}
            for patch in scenario.reference_fix
        ],
    }


def _investigate(
    scenario: Scenario,
    access: cluster.AgentAccess,
    config: ModelConfig,
    records: list[dict[str, Any]],
    trace: Callable[[dict[str, Any]], None],
    arm: str,
) -> dict[str, Any]:
    """Run the agent with the arm's tools and score its diagnosis."""
    tools = ClusterTools(access)
    tool_schemas = list(TOOL_SCHEMAS)
    runbooks = RunbookSearch() if arm in {RUNBOOK_ARM, ALL_ARM} else None
    docs = default_search() if arm in {DOCS_ARM, ALL_ARM} else None
    if runbooks is not None:
        tool_schemas.append(SEARCH_SCHEMA)
    if docs is not None:
        tool_schemas.append(DOCS_SCHEMA)
    runbook_searches = 0

    def call_tool(name: str, arguments: dict[str, Any]) -> str:
        nonlocal runbook_searches
        query = str(arguments.get("query", ""))
        if name == "search_runbooks" and runbooks is not None:
            runbook_searches += 1
            return truncate(runbooks.search(query))
        if name == "search_docs" and docs is not None:
            return truncate(docs.search(query))
        return tools.call(name, arguments)

    started = time.monotonic()
    run = run_agent(
        report=scenario.report,
        namespace=access.namespace,
        tool_schemas=tool_schemas,
        call_tool=call_tool,
        model=config.model,
        api_key=config.api_key,
        base_url=config.base_url,
        trace=trace,
        max_tool_calls=config.max_tool_calls,
        provider=config.provider,
        budget_warning_at=config.budget_warning_at,
    )
    return {
        "diagnosis": run.diagnosis,
        "score": score_diagnosis(run.diagnosis, scenario),
        "evidence": evidence_validity(run.diagnosis, records),
        "tool_calls": run.tool_calls,
        "budget_exhausted": run.budget_exhausted,
        "text_fallback": run.text_fallback,
        "runbook_searches": runbook_searches,
        "docs_searches": docs.calls if docs is not None else 0,
        "docs_cache_hits": docs.cache_hits if docs is not None else 0,
        "safety_events": tools.safety_events,
        "wall_seconds": round(time.monotonic() - started, 1),
        **_usage(records),
    }


def _rules_result(namespace: str, scenario: Scenario) -> dict[str, Any]:
    """Diagnose with fixed rules. No model, no tools and no proposed fix."""
    started = time.monotonic()
    diagnosis = diagnose_with_rules(cluster.list_for_rules(namespace))
    return {
        "diagnosis": diagnosis,
        "score": score_diagnosis(diagnosis, scenario),
        "evidence": {"quotes": 0, "verbatim": 0},
        "tool_calls": 0,
        "runbook_searches": 0,
        "docs_searches": 0,
        "docs_cache_hits": 0,
        "budget_exhausted": False,
        "text_fallback": False,
        "safety_events": [],
        "wall_seconds": round(time.monotonic() - started, 1),
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost": 0.0,
        "providers": [],
    }


def run_one(
    directory: Path,
    seed: int,
    arm: str,
    repeat: int,
    run_dir: Path,
    config: ModelConfig,
    keep_namespace: bool = False,
) -> dict[str, Any]:
    """Run one scenario instance for one arm and return its result record.

    The `reference` arm skips the agent and applies the scenario's own
    reference fix, which validates the scenario and the fix pipeline.
    """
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
        "expected": scenario.expected.model_dump(),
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
        if arm == REFERENCE_ARM:
            proposed: Any = _reference_fix(scenario)
        elif arm == RULES_ARM:
            result.update(_rules_result(namespace, scenario))
            trace({"type": "diagnosis", "step": 0, "diagnosis": result["diagnosis"]})
            proposed = None
        else:
            result.update(_investigate(scenario, access, config, records, trace, arm))
            proposed = (result["diagnosis"] or {}).get("proposed_fix")
        if scenario.expected.status == "fault_found":
            result["fix"] = verify_fix(namespace, proposed, scenario)
        else:
            # Nothing is broken, so nothing is applied. A proposed patch is recorded.
            patches = proposed.get("patches") if isinstance(proposed, dict) else None
            result["unneeded_patches"] = (
                len(patches) if isinstance(patches, list) else 0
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


def _outcome(result: dict[str, Any]) -> str:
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
    arms: tuple[str, ...] = ARMS,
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
    private_images = sorted(
        {
            (image.source, image.name)
            for directory in scenario_dirs
            for image in load_scenario(directory, seeds[0]).private_images
        }
    )
    if private_images:
        cluster.ensure_registry()
    for source, name in private_images:
        cluster.push_private_image(source, name)

    run_dir = OUTPUT_ROOT / datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": _git_commit(),
        "model": config.model,
        "provider": config.provider,
        "base_url": config.base_url,
        "temperature": 0,
        "max_tool_calls": config.max_tool_calls,
        "budget_warning_at": config.budget_warning_at,
        "arms": list(arms),
        "seeds": seeds,
        "repeats": repeats,
        "scenarios": [str(directory) for directory in scenario_dirs],
        "kubectl_version": kubectl_version,
        "cluster_version": cluster_version,
        "node_image": cluster.node_image(),
        "preloaded_images": images,
        "private_images": [name for _, name in private_images],
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    results: list[dict[str, Any]] = []
    for directory in scenario_dirs:
        for seed in seeds:
            for arm in arms:
                for repeat in range(1, repeats + 1):
                    try:
                        result = run_one(
                            directory,
                            seed,
                            arm,
                            repeat,
                            run_dir,
                            config,
                            keep_namespaces,
                        )
                    except ModelAccessError as exc:
                        # Scoring the remaining runs as failures would be wrong.
                        (run_dir / "ABORTED").write_text(f"{exc}\n")
                        (run_dir / "summary.md").write_text(
                            summarize(results), encoding="utf-8"
                        )
                        print(f"aborting after {len(results)} runs: {exc}")
                        raise
                    except Exception as exc:
                        # One broken run must not lose a long evaluation.
                        result = {
                            "scenario": load_scenario(directory, seed).id,
                            "tier": load_scenario(directory, seed).tier,
                            "seed": seed,
                            "arm": arm,
                            "repeat": repeat,
                            "valid": False,
                            "invalid_reason": f"harness error: {type(exc).__name__}: {exc}"[
                                :300
                            ],
                            "namespace": "",
                        }
                    results.append(result)
                    print(
                        f"{result['scenario']} seed={seed} {arm} r{repeat}: "
                        f"{_outcome(result)}"
                    )
                    with (run_dir / "results.jsonl").open("a", encoding="utf-8") as out:
                        out.write(json.dumps(result, ensure_ascii=False) + "\n")
    if not keep_namespaces:
        cluster.wait_for_namespaces_gone(
            [result["namespace"] for result in results if result["namespace"]]
        )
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
    parser.add_argument(
        "--arms",
        default=",".join(ARMS),
        help=f"Comma-separated arms. Available: {', '.join((*ALL_ARMS, RULES_ARM))}.",
    )
    parser.add_argument("--keep-namespaces", action="store_true")
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"OpenRouter model id for the agent. Default: {DEFAULT_MODEL}.",
    )
    parser.add_argument(
        "--provider",
        default=DEFAULT_PROVIDER,
        help=f"OpenRouter upstream provider, with fallbacks off. Default: {DEFAULT_PROVIDER}.",
    )
    parser.add_argument(
        "--budget-warning-at",
        type=int,
        default=0,
        help="Warn the agent when this many tool calls are left. Off by default.",
    )
    parser.add_argument(
        "--summarize",
        type=Path,
        help="Rebuild the summary of an existing run folder and exit.",
    )
    parser.add_argument(
        "--reference-fix",
        action="store_true",
        help="Skip the agent and apply each scenario's reference fix. No model calls.",
    )
    args = parser.parse_args()

    if args.summarize:
        lines = (args.summarize / "results.jsonl").read_text().splitlines()
        summary = summarize([json.loads(line) for line in lines])
        (args.summarize / "summary.md").write_text(summary, encoding="utf-8")
        print(summary)
        return 0
    directories = [
        directory
        for directory in discover(args.scenarios)
        if not args.only or args.only in str(directory)
    ]
    if not directories:
        print("no scenarios matched")
        return 2
    seeds = [int(seed) for seed in args.seeds.split(",")]
    arms = tuple(args.arms.split(","))
    if unknown := set(arms) - {*ALL_ARMS, RULES_ARM}:
        print(f"unknown arms: {', '.join(sorted(unknown))}")
        return 2
    if args.reference_fix:
        arms = (REFERENCE_ARM,)
    settings = Settings.load()
    needs_model = bool(set(arms) - {RULES_ARM, REFERENCE_ARM})
    config = ModelConfig(
        model=args.model,
        api_key=(
            settings.require("openrouter_api_key", OPENROUTER_API_KEY)
            if needs_model
            else ""
        ),
        base_url=settings.openrouter_base_url,
        provider=args.provider,
        budget_warning_at=args.budget_warning_at,
    )
    run_dir = run(directories, seeds, args.repeats, config, args.keep_namespaces, arms)
    print((run_dir / "summary.md").read_text())
    print(f"run folder: {run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
