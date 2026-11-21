"""Evaluation harness: run scenarios against the kind cluster and score them.

Usage:
    uv run python -m triage.harness --seeds 1,2 --repeats 1
    uv run python -m triage.harness --only image-pull --seeds 1
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from triage import cluster, prompts, runbooks
from triage.agent import (
    SUBMIT_SCHEMA,
    ModelUnavailableError,
    endpoint_snapshot,
    run_agent,
)
from triage.arms import DEFAULT_ARMS, REFERENCE, SELECTABLE_ARMS, Arm, arm_named
from triage.docs import DOCS_SCHEMA, default_search
from triage.fix import verify_fix
from triage.result import RunResult, read_results, write_results
from triage.rules import diagnose as diagnose_with_rules
from triage.runbooks import RUNBOOK_DIR, SEARCH_SCHEMA, RunbookSearch
from triage.scenario import Scenario, discover, load_scenario
from triage.scenario_setup import InvalidScenarioError, prepare, rbac_self_check
from triage.scoring import (
    evidence_validity,
    score_diagnosis,
    score_other_findings,
    usage,
)
from triage.settings import OPENROUTER_API_KEY, Settings
from triage.summary import OUTPUT_ROOT, outcome, summarize
from triage.tools import TOOL_SCHEMAS, ClusterTools, truncate

if TYPE_CHECKING:
    from collections.abc import Callable

# The agent's model is a dated snapshot pinned to one endpoint, so results can
# be cited against fixed weights and routing can't change between calls.
# "deepinfra/fp8" is DeepInfra's standard tier; routing by the name "DeepInfra"
# reached the same endpoint, so runs before the tag pin are comparable.
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1017"
DEFAULT_PROVIDER = "deepinfra/fp8"
DEFAULT_QUANTIZATION = "fp8"


@dataclass(frozen=True)
class ModelConfig:
    model: str
    api_key: str
    base_url: str
    max_tool_calls: int = 15
    provider: str | None = None
    # Precision the endpoint must report; None turns the filter off.
    quantization: str | None = None
    # Sampling seed sent to the model. Off by default, so behavior is unchanged.
    seed: int | None = None
    # Warn the agent when this many tool calls are left. 0 turns the warning off.
    budget_warning_at: int = 0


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
    arm: Arm,
) -> dict[str, Any]:
    """Run the agent with the arm's tools. Returns the RunResult fields it sets."""
    tools = ClusterTools(access)
    tool_schemas = list(TOOL_SCHEMAS)
    runbooks = RunbookSearch() if arm.runbooks else None
    docs = default_search() if arm.docs else None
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
        quantization=config.quantization,
        seed=config.seed,
        budget_warning_at=config.budget_warning_at,
    )
    return {
        "diagnosis": run.diagnosis,
        "score": score_diagnosis(run.diagnosis, scenario),
        "other_findings": score_other_findings(run.diagnosis, scenario),
        "evidence": evidence_validity(run.diagnosis, records),
        "tool_calls": run.tool_calls,
        "budget_exhausted": run.budget_exhausted,
        "text_fallback": run.text_fallback,
        "runbook_searches": runbook_searches,
        "docs_searches": docs.calls if docs is not None else 0,
        "docs_cache_hits": docs.cache_hits if docs is not None else 0,
        "safety_events": tools.safety_events,
        "wall_seconds": round(time.monotonic() - started, 1),
        **usage(records),
    }


def _rules_result(namespace: str, scenario: Scenario) -> dict[str, Any]:
    """Diagnose with fixed rules. No model, no tools and no proposed fix."""
    started = time.monotonic()
    diagnosis = diagnose_with_rules(cluster.list_for_rules(namespace))
    return {
        "diagnosis": diagnosis,
        "score": score_diagnosis(diagnosis, scenario),
        "wall_seconds": round(time.monotonic() - started, 1),
    }


def run_one(
    directory: Path,
    seed: int,
    arm: Arm,
    repeat: int,
    run_dir: Path,
    config: ModelConfig,
    keep_namespace: bool = False,
) -> RunResult:
    """Run one scenario instance for one arm and return its result record.

    The `reference` arm skips the agent and applies the scenario's own
    reference fix, which validates the scenario and the fix pipeline.
    """
    scenario = load_scenario(directory, seed)
    slug = scenario.id.replace("/", "_")
    trace_path = run_dir / "traces" / f"{slug}-{seed}-{arm.name}-r{repeat}.jsonl"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []

    def trace(record: dict[str, Any]) -> None:
        records.append(record)
        with trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    # The fields this run sets. They become a RunResult once, at the end.
    fields: dict[str, Any] = {}
    namespace = cluster.create_namespace()
    try:
        access = cluster.grant_agent_access(namespace)
        rbac = rbac_self_check(namespace)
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
                "arm": arm.name,
                "repeat": repeat,
                "model": config.model,
                "temperature": 0,
                "max_tool_calls": config.max_tool_calls,
                "harness": harness_record,
            }
        )
        if arm.kind == "reference":
            proposed: Any = _reference_fix(scenario)
        elif arm.kind == "rules":
            fields.update(_rules_result(namespace, scenario))
            trace({"type": "diagnosis", "step": 0, "diagnosis": fields["diagnosis"]})
            proposed = None
        else:
            fields.update(_investigate(scenario, access, config, records, trace, arm))
            proposed = (fields["diagnosis"] or {}).get("proposed_fix")
        if scenario.expected.status == "fault_found":
            fields["fix"] = verify_fix(namespace, proposed, scenario)
        else:
            # Nothing is broken, so nothing is applied. A proposed patch is recorded.
            patches = proposed.get("patches") if isinstance(proposed, dict) else None
            fields["unneeded_patches"] = (
                len(patches) if isinstance(patches, list) else 0
            )
    except InvalidScenarioError as exc:
        fields.update({"valid": False, "invalid_reason": str(exc)})
    finally:
        if not keep_namespace:
            cluster.delete_namespace(namespace)
    result = RunResult(
        scenario=scenario.id,
        tier=scenario.tier,
        seed=seed,
        arm=arm.name,
        repeat=repeat,
        namespace=namespace,
        expected=scenario.expected.model_dump(),
        trace=str(trace_path),
        **fields,
    )
    trace({"type": "result", **result.to_json()})
    return result


def _git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    return result.stdout.strip()


def prompt_text() -> str:
    """Everything fixed the model is told in any arm: the prompts and tool schemas.

    Hashed into the manifest as a check on PROMPT_VERSION. Per-run values
    (namespace, incident report) and tool error strings are not included.
    """
    tools = [*TOOL_SCHEMAS, SEARCH_SCHEMA, DOCS_SCHEMA, SUBMIT_SCHEMA]
    sections = [
        ("System prompt", prompts.SYSTEM_PROMPT),
        ("User message", prompts.USER_PROMPT),
        ("Budget warning", prompts.BUDGET_WARNING),
        ("Final prompt (budget used up)", prompts.FINAL_PROMPT),
        ("Text fallback prompt", prompts.TEXT_FALLBACK_PROMPT),
        ("Tools", json.dumps(tools, indent=2, sort_keys=True)),
    ]
    return "".join(
        f"## {title}\n\n```\n{body.strip()}\n```\n\n" for title, body in sections
    )


def prompt_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _input_files(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file()
        and not any(
            part.startswith(".") or part == "__pycache__"
            for part in path.relative_to(root).parts
        )
    )


def tree_sha(root: Path) -> str:
    """A hash of every file under root, names included. Dotfiles are skipped."""
    digest = hashlib.sha256()
    for path in _input_files(root):
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()[:12]


class StaleRunbookIndexError(RuntimeError):
    """The runbook index doesn't match the runbook files."""


def check_runbook_index() -> dict[str, Any]:
    """Stop before any run if the index differs from the files or the settings.

    The agent's search results come from the chunks stored in the index, and
    which chunks come back depends on the retrieval settings. The saved copy
    of the files describes a run only if all of it matches. Returns what the
    manifest records: the indexed chunks' hash and the retrieval settings.
    """
    index = runbooks.read_index()
    retrieval = runbooks.retrieval_settings()
    problems = runbooks.index_problems(
        index, runbooks.load_chunks(RUNBOOK_DIR), retrieval
    )
    if problems:
        raise StaleRunbookIndexError(
            "the runbook index is out of date; run `uv run python -m triage.runbooks "
            "index`:\n  " + "\n  ".join(problems)
        )
    return {
        "runbook_index_sha": runbooks.chunks_sha(index.chunks),
        "retrieval": retrieval,
    }


def save_inputs(run_dir: Path, sources: dict[str, Path]) -> dict[str, str]:
    """Copy each input folder into run_dir/inputs and return its hash by name.

    With the copies, `diff -r` between two run folders shows what changed,
    without needing the git history.
    """
    hashes = {}
    for name, root in sources.items():
        target = run_dir / "inputs" / name
        for path in _input_files(root):
            destination = target / path.relative_to(root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
        hashes[f"{name}_sha"] = tree_sha(root)
    return hashes


@dataclass(frozen=True)
class _Job:
    directory: Path
    seed: int
    arm: Arm
    repeat: int


def _run_job(
    job: _Job,
    run_dir: Path,
    config: ModelConfig,
    keep_namespace: bool,
    stop: threading.Event,
) -> RunResult | None:
    """One run. Any failure but an unreachable model becomes an invalid result.

    Returns None without running once a run has found the model unreachable,
    so no new run starts after that.
    """
    if stop.is_set():
        return None
    try:
        return run_one(
            job.directory,
            job.seed,
            job.arm,
            job.repeat,
            run_dir,
            config,
            keep_namespace,
        )
    except ModelUnavailableError:
        # Set here, not by the caller, so the next job this worker takes
        # already sees it.
        stop.set()
        raise
    except Exception as exc:
        # One broken run must not lose a long evaluation.
        scenario = load_scenario(job.directory, job.seed)
        reason = f"harness error: {type(exc).__name__}: {exc}"
        return RunResult(
            scenario=scenario.id,
            tier=scenario.tier,
            seed=job.seed,
            arm=job.arm.name,
            repeat=job.repeat,
            valid=False,
            invalid_reason=reason[:300],
        )


def run(
    scenario_dirs: list[Path],
    seeds: list[int],
    repeats: int,
    config: ModelConfig,
    keep_namespaces: bool = False,
    arms: tuple[Arm, ...] = DEFAULT_ARMS,
    workers: int = 1,
    scenario_root: Path = Path("scenarios"),
) -> Path:
    """Run every scenario, seed, arm and repeat. Returns the run folder.

    Each run has its own namespace, so `workers` runs can go at once. Results
    are written in the order runs finish.
    """
    index = check_runbook_index() if any(arm.runbooks for arm in arms) else None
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
    manifest: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": _git_commit(),
        "model": config.model,
        "provider": config.provider,
        "quantization": config.quantization,
        "model_seed": config.seed,
        "base_url": config.base_url,
        "temperature": 0,
        "max_tool_calls": config.max_tool_calls,
        "budget_warning_at": config.budget_warning_at,
        "arms": [arm.name for arm in arms],
        "seeds": seeds,
        "repeats": repeats,
        "workers": workers,
        "scenarios": [str(directory) for directory in scenario_dirs],
        "kubectl_version": kubectl_version,
        "cluster_version": cluster_version,
        "node_image": cluster.node_image(),
        "preloaded_images": images,
        "private_images": [name for _, name in private_images],
    }
    if index:
        manifest |= index
    manifest |= save_inputs(
        run_dir, {"scenarios": scenario_root, "runbooks": RUNBOOK_DIR}
    )
    if any(arm.uses_model for arm in arms):
        prompt = prompt_text()
        manifest["prompt_version"] = prompts.PROMPT_VERSION
        manifest["prompt_sha"] = prompt_sha(prompt)
        (run_dir / "prompt.md").write_text(
            f"# Prompt {prompts.PROMPT_VERSION} (`{manifest['prompt_sha']}`)\n\n{prompt}",
            encoding="utf-8",
        )
        manifest["provider_endpoints"] = endpoint_snapshot(
            config.base_url, config.model, config.provider
        )
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    jobs = [
        _Job(directory, seed, arm, repeat)
        for directory in scenario_dirs
        for seed in seeds
        for arm in arms
        for repeat in range(1, repeats + 1)
    ]
    results: list[RunResult] = []
    aborted: ModelUnavailableError | None = None
    stop = threading.Event()
    # One worker runs the jobs in order, exactly as a serial loop would.
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = [
            pool.submit(_run_job, job, run_dir, config, keep_namespaces, stop)
            for job in jobs
        ]
        for future in as_completed(futures):
            try:
                result = future.result()
            except ModelUnavailableError as exc:
                # Scoring the remaining runs as failures would be wrong. Runs
                # already in flight finish and are kept; the rest never start.
                aborted = aborted or exc
                continue
            if result is None:
                continue
            results.append(result)
            print(
                f"{result.scenario} seed={result.seed} {result.arm} "
                f"r{result.repeat}: {outcome(result)}"
            )
            write_results(run_dir / "results.jsonl", [result], append=True)
    finally:
        # Also covers Ctrl-C: queued runs are skipped, and runs in flight
        # finish and delete their namespaces.
        stop.set()
        pool.shutdown(wait=True)
    if aborted is not None:
        (run_dir / "ABORTED").write_text(f"{aborted}\n")
        (run_dir / "summary.md").write_text(summarize(results), encoding="utf-8")
        print(f"aborting after {len(results)} runs: {aborted}")
        raise aborted
    if not keep_namespaces:
        cluster.wait_for_namespaces_gone(
            [result.namespace for result in results if result.namespace]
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
        default=",".join(arm.name for arm in DEFAULT_ARMS),
        help=(
            "Comma-separated arms. Available: "
            f"{', '.join(arm.name for arm in SELECTABLE_ARMS)}."
        ),
    )
    parser.add_argument("--keep-namespaces", action="store_true")
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Runs to execute at once, each in its own namespace. Default: 1.",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"OpenRouter model id for the agent. Default: {DEFAULT_MODEL}.",
    )
    parser.add_argument(
        "--provider",
        default=DEFAULT_PROVIDER,
        help=(
            "OpenRouter provider or endpoint tag, with fallbacks off. "
            f"Default: {DEFAULT_PROVIDER}."
        ),
    )
    parser.add_argument(
        "--quantization",
        default=DEFAULT_QUANTIZATION,
        help=(
            "Precision the endpoint must report; an empty string turns the "
            f"filter off. Default: {DEFAULT_QUANTIZATION}."
        ),
    )
    parser.add_argument(
        "--model-seed",
        type=int,
        help="Sampling seed sent to the model. Off by default.",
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
        summary = summarize(read_results(args.summarize / "results.jsonl"))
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
    names = args.arms.split(",")
    selectable = {arm.name for arm in SELECTABLE_ARMS}
    if unknown := set(names) - selectable:
        print(f"unknown arms: {', '.join(sorted(unknown))}")
        return 2
    arms = (REFERENCE,) if args.reference_fix else tuple(map(arm_named, names))
    settings = Settings.load()
    needs_model = any(arm.uses_model for arm in arms)
    config = ModelConfig(
        model=args.model,
        api_key=(
            settings.require("openrouter_api_key", OPENROUTER_API_KEY)
            if needs_model
            else ""
        ),
        base_url=settings.openrouter_base_url,
        provider=args.provider,
        quantization=args.quantization or None,
        seed=args.model_seed,
        budget_warning_at=args.budget_warning_at,
    )
    if args.workers < 1:
        print("--workers must be at least 1")
        return 2
    run_dir = run(
        directories,
        seeds,
        args.repeats,
        config,
        args.keep_namespaces,
        arms,
        args.workers,
        args.scenarios,
    )
    print((run_dir / "summary.md").read_text())
    print(f"run folder: {run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
