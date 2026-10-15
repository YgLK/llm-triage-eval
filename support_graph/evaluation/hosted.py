"""LangSmith-hosted evaluation target and orchestration."""

from __future__ import annotations

import tempfile
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import TYPE_CHECKING, Any

from support_graph.artifacts import (
    EvalRunArtifacts,
    build_trace_file,
    project_relative_path,
)
from support_graph.evaluation.contracts import (
    ExperimentSnapshot,
    GateResult,
    HostedEvaluation,
    LangSmithGateway,
)
from support_graph.evaluation.datasets import publish_dataset
from support_graph.evaluation.evaluate import (
    RAGTriadJudge,
    _runtime_error_record,
    failure_label,
    has_rag_eval_fields,
    prediction_metrics,
    prediction_record,
    write_eval_run,
)
from support_graph.evaluation.metadata import GitState, build_experiment_metadata
from support_graph.evaluation.policy import RegressionPolicy, compare_experiments
from support_graph.providers import (
    chat_provider as resolved_chat_provider,
)
from support_graph.providers import (
    chat_provider_base_url,
    embedding_provider_base_url,
)
from support_graph.providers import (
    embedding_provider as resolved_embedding_provider,
)
from support_graph.runtime.graph import resolve_runtime_resources_async, run_graph_async
from support_graph.runtime.traces import write_trace_event

if TYPE_CHECKING:
    from support_graph.config.runtime import RuntimeConfig


def build_hosted_target(
    *,
    config: RuntimeConfig,
    run_graph_func: Any,
    runtime_resources: Any,
    artifacts: EvalRunArtifacts | None = None,
) -> Any:
    """Build a graph target that keeps local traces only when artifacts are given."""

    async def target(inputs: dict[str, Any]) -> dict[str, Any]:
        example = inputs["example"]
        example_id = str(example["example_id"])
        with tempfile.TemporaryDirectory(prefix="support-graph-trace-") as temp_dir:
            trace_path = (
                artifacts.trace_path(build_trace_file(example_id))
                if artifacts is not None
                else Path(temp_dir) / f"{example_id}.jsonl"
            )
            trace_path.parent.mkdir(parents=True, exist_ok=True)
            kwargs = {
                "example": example,
                "config": config,
                "run_id": f"langsmith-{example_id}-{uuid.uuid4().hex[:8]}",
                "trace_path": trace_path,
                "max_attempts": config.max_retrieval_attempts,
            }
            if runtime_resources is not None:
                kwargs["_runtime_resources"] = runtime_resources
            try:
                prediction = await run_graph_func(**kwargs)
            except Exception as exc:
                if artifacts is not None:
                    write_trace_event(
                        trace_path,
                        {
                            "kind": "error",
                            "node": "run_graph_async",
                            "run_id": kwargs["run_id"],
                            "example_id": example_id,
                            "exception_type": type(exc).__name__,
                            "error": str(exc),
                        },
                    )
                raise
            trace_summary = dict(prediction.get("trace_summary", {}))
            trace_summary.pop("trace_path", None)
            return {**prediction, "trace_summary": trace_summary}

    return target


def feedback_from_record(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert a prediction record to LangSmith feedback entries."""
    feedback: list[dict[str, Any]] = []
    for key, value in sorted(record["metrics"].items()):
        if isinstance(value, bool | int | float):
            feedback.append({"key": key, "score": float(value)})
    feedback.extend(
        [
            {"key": "decision", "value": str(record.get("decision", ""))},
            {
                "key": "failure_label",
                "value": str(record.get("failure_label") or "none"),
            },
        ]
    )
    return feedback


def build_feedback_evaluator(
    *,
    config: RuntimeConfig,
    policy: RegressionPolicy,
    judge: RAGTriadJudge | Any | None,
    records: dict[str, dict[str, Any]] | None = None,
    trace_path_for: Callable[[str], str] | None = None,
) -> Any:
    """Build an evaluator that records scorer failures as feedback errors."""

    async def evaluator(run: Any, example: Any) -> list[dict[str, Any]]:
        try:
            source_example = _source_example(example)
            prediction = _mapping_value(run, "outputs")
            if not isinstance(prediction, dict):
                raise ValueError("LangSmith run has no prediction outputs")
            metrics = prediction_metrics(
                source_example,
                prediction,
                retrieval_top_k=config.retrieval_top_k,
            )
            if (
                judge is not None
                and judge.enabled
                and has_rag_eval_fields(source_example)
            ):
                verdict = await judge.evaluate(
                    query=str(
                        source_example.get("latest_user_utterance")
                        or source_example.get("target_turn", {}).get("utterance", "")
                    ),
                    answer=str(prediction.get("response_text", "")),
                    context=_retrieved_context(prediction),
                    required_points=source_example.get("required_points", []),
                    forbidden_claims=source_example.get("forbidden_claims", []),
                )
                if verdict is not None:
                    metrics = prediction_metrics(
                        source_example,
                        prediction,
                        retrieval_top_k=config.retrieval_top_k,
                        judge_verdict=verdict,
                    )
            record = prediction_record(
                source_example,
                prediction,
                metrics,
                failure_label=failure_label(source_example, prediction, metrics),
            )
            if records is not None:
                example_id = str(source_example["example_id"])
                if trace_path_for is not None:
                    record["trace_summary"] = {
                        **dict(record.get("trace_summary") or {}),
                        "trace_path": trace_path_for(example_id),
                    }
                records[example_id] = record
            return feedback_from_record(record)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            return [{"key": key, "error": error} for key in policy.required_feedback]

    return evaluator


async def run_hosted_evaluation(
    *,
    gateway: LangSmithGateway,
    examples: list[dict[str, Any]],
    config: RuntimeConfig,
    domain: str,
    subset: str,
    policy: RegressionPolicy,
    corpus_ref: str,
    corpus_manifest_path: Path,
    git_state: GitState,
    max_concurrency: int = 1,
    run_graph_func: Any = run_graph_async,
    judge: RAGTriadJudge | None = None,
    experiment_metadata: dict[str, Any] | None = None,
    baseline: ExperimentSnapshot | None = None,
    artifacts: EvalRunArtifacts | None = None,
    project_root: Path | None = None,
    split: str | None = None,
    notes: str | None = None,
) -> HostedEvaluation:
    """Execute one LangSmith candidate experiment and classify its result."""
    config.validate_for_hosted_eval()
    if max_concurrency <= 0:
        raise ValueError("max_concurrency must be positive")
    if not policy.metrics:
        raise ValueError("Regression policy must define at least one metric")
    if artifacts is not None and (project_root is None or split is None):
        raise ValueError(
            "artifacts require project_root and split for the local run manifest"
        )

    dataset = await publish_dataset(
        gateway,
        domain=domain,
        subset=subset,
        examples=examples,
    )
    runtime_resources = (
        await resolve_runtime_resources_async(config)
        if run_graph_func is run_graph_async
        else None
    )
    target = build_hosted_target(
        config=config,
        run_graph_func=run_graph_func,
        runtime_resources=runtime_resources,
        artifacts=artifacts,
    )
    collected_records: dict[str, dict[str, Any]] | None = None
    trace_path_for = None
    if artifacts is not None:
        assert project_root is not None
        collected_records = {}

        def trace_path_for(example_id: str) -> str:
            return project_relative_path(
                artifacts.trace_path(build_trace_file(example_id)),
                project_root,
            )

    evaluator = build_feedback_evaluator(
        config=config,
        policy=policy,
        judge=judge,
        records=collected_records,
        trace_path_for=trace_path_for,
    )
    metadata = build_experiment_metadata(
        config=config,
        dataset=dataset,
        domain=domain,
        subset=subset,
        corpus_ref=corpus_ref,
        corpus_manifest_path=corpus_manifest_path,
        evaluator_versions={"deterministic": "1", "rag_triad": "1"},
        judge_provider=None,
        judge_model=None,
        git_state=git_state,
        started_at=datetime.now(UTC),
        example_count=len(examples),
    )
    if experiment_metadata:
        metadata.update(experiment_metadata)
    metadata["status"] = "running"

    experiment = await gateway.evaluate(
        target=target,
        dataset_name=dataset.name,
        evaluators=[evaluator],
        metadata=metadata,
        experiment_prefix=f"support-graph-{domain}-{subset}",
        max_concurrency=max_concurrency,
    )
    aggregate = _aggregate_feedback(experiment)
    candidate_reasons = _candidate_reasons(experiment, policy)
    completed_metadata = {
        **metadata,
        "completed_at": datetime.now(UTC).isoformat(),
        "example_count": len(experiment.results),
        "status": "invalid" if candidate_reasons else "completed",
    }
    completed_experiment = await gateway.update_experiment_metadata(
        experiment.id,
        completed_metadata,
    )
    if baseline is None:
        from support_graph.evaluation.baselines import find_promoted_baseline

        baseline = await find_promoted_baseline(gateway, dataset)
    if candidate_reasons:
        gate = GateResult(
            status="invalid",
            baseline_experiment_id=baseline.id if baseline else None,
            candidate_experiment_id=experiment.id,
            reasons=candidate_reasons,
        )
    elif baseline is None:
        gate = GateResult(
            status="invalid",
            baseline_experiment_id=None,
            candidate_experiment_id=experiment.id,
            reasons=("No promoted baseline for dataset",),
        )
    else:
        gate = compare_experiments(completed_experiment, baseline, policy)

    output_dir: Path | None = None
    if artifacts is not None:
        assert project_root is not None and split is not None
        records = _ordered_local_records(
            examples,
            experiment,
            collected_records or {},
            artifacts=artifacts,
            project_root=project_root,
            retrieval_top_k=config.retrieval_top_k,
        )
        manifest = _local_run_manifest(
            artifacts.run_id,
            domain=domain,
            split=split,
            subset=subset,
            examples=examples,
            config=config,
            corpus_manifest_path=corpus_manifest_path,
            judge=judge,
            notes=notes,
            gate=gate,
            experiment=completed_experiment,
        )
        await write_eval_run(
            artifacts,
            records=records,
            manifest=manifest,
            subset_label=f"{domain} {split} / {subset}",
            notes=notes,
            retrieval_top_k=config.retrieval_top_k,
            project_root=project_root,
            gate={
                "status": gate.status,
                "reasons": list(gate.reasons),
                "deltas": [
                    {
                        **asdict(delta),
                        "regressed_example_ids": list(delta.regressed_example_ids),
                    }
                    for delta in gate.deltas
                ],
            },
        )
        output_dir = artifacts.output_dir
    return HostedEvaluation(
        experiment=completed_experiment,
        aggregate_metrics=aggregate,
        gate=gate,
        output_dir=output_dir,
    )


def _ordered_local_records(
    examples: list[dict[str, Any]],
    experiment: ExperimentSnapshot,
    collected: dict[str, dict[str, Any]],
    *,
    artifacts: EvalRunArtifacts,
    project_root: Path,
    retrieval_top_k: int,
) -> list[dict[str, Any]]:
    """Prediction records in input order, filling gaps from execution errors."""
    results_by_id = {result.example_id: result for result in experiment.results}
    records: list[dict[str, Any]] = []
    for example in examples:
        example_id = str(example["example_id"])
        record = collected.get(example_id)
        if record is None:
            result = results_by_id.get(example_id)
            error_text = result.error if result is not None else None
            if error_text is None and result is not None:
                error_text = next(
                    (item.error for item in result.feedback if item.error), None
                )
            record = _runtime_error_record(
                example,
                RuntimeError(error_text or "no evaluation result"),
                trace_path=project_relative_path(
                    artifacts.trace_path(build_trace_file(example_id)),
                    project_root,
                ),
                retrieval_top_k=retrieval_top_k,
            )
        records.append(record)
    return records


def _local_run_manifest(
    run_id: str,
    *,
    domain: str,
    split: str,
    subset: str,
    examples: list[dict[str, Any]],
    config: RuntimeConfig,
    corpus_manifest_path: Path,
    judge: RAGTriadJudge | None,
    notes: str | None,
    gate: GateResult,
    experiment: ExperimentSnapshot,
) -> dict[str, Any]:
    """Local run manifest mirroring evaluate.write_eval_run's hosted shape."""
    return {
        "run_id": run_id,
        "created_at": datetime.now(UTC).isoformat(),
        "dataset_root": str(corpus_manifest_path.parent),
        "domains": [domain],
        "split": split,
        "eval_subset": subset,
        "subset_label": f"{domain} {split} / {subset}",
        "target_modes": sorted(
            {example.get("target_mode", "answer") for example in examples}
        ),
        "provider": {
            "type": str(resolved_chat_provider(config)),
            "chat_base_url": chat_provider_base_url(config),
            "embedding_type": str(resolved_embedding_provider(config)),
            "embedding_base_url": embedding_provider_base_url(config)
            if config.embedding_model
            else None,
            "chat_model": config.chat_model,
            "embedding_model": config.embedding_model,
        },
        "chunking": {
            "strategy": "section_with_deterministic_subchunks",
            "max_tokens_per_chunk": 512,
        },
        "retrieval": {
            "top_k": config.retrieval_top_k,
            "candidate_k": config.retrieval_candidate_k,
            "max_attempts": config.max_retrieval_attempts,
            "use_history": True,
            "content_only_reasoning": bool(config.content_only_reasoning),
            "neighbor_expansion": bool(config.neighbor_expansion),
        },
        "graph": {
            "enable_retry": config.llm_max_retries > 1,
            "decision_policy_version": "v1",
        },
        "rag_eval": {
            "enabled": any(has_rag_eval_fields(ex) for ex in examples),
            "judge_enabled": bool(judge is not None and judge.enabled),
            "answer_types": sorted(
                {str(ex.get("answer_type")) for ex in examples if ex.get("answer_type")}
            ),
        },
        "prompt_version": config.prompt_version,
        "notes": notes or "LangSmith-hosted eval run.",
        "gate": {
            "status": gate.status,
            "baseline_experiment_id": gate.baseline_experiment_id,
            "candidate_experiment_id": gate.candidate_experiment_id,
            "deltas": [asdict(delta) for delta in gate.deltas],
            "reasons": list(gate.reasons),
        },
        "langsmith": {
            "experiment_id": experiment.id,
            "url": experiment.url,
        },
    }


def _source_example(example: Any) -> dict[str, Any]:
    inputs = _mapping_value(example, "inputs")
    if not isinstance(inputs, Mapping) or not isinstance(inputs.get("example"), dict):
        raise ValueError("LangSmith example is missing inputs.example")
    return inputs["example"]


def _mapping_value(value: Any, key: str) -> Any:
    if isinstance(value, Mapping):
        return value.get(key)
    return getattr(value, key, None)


def _retrieved_context(prediction: dict[str, Any]) -> str:
    return "\n\n".join(
        str(chunk.get("text", ""))
        for chunk in prediction.get("retrieved_chunks", [])
        if str(chunk.get("text", "")).strip()
    )


def _aggregate_feedback(experiment: ExperimentSnapshot) -> dict[str, float]:
    values: defaultdict[str, list[float]] = defaultdict(list)
    for result in experiment.results:
        for feedback in result.feedback:
            if feedback.score is not None and feedback.error is None:
                values[feedback.key].append(feedback.score)
    return {key: mean(scores) for key, scores in sorted(values.items())}


def _candidate_reasons(
    experiment: ExperimentSnapshot,
    policy: RegressionPolicy,
) -> tuple[str, ...]:
    reasons: list[str] = []
    for result in experiment.results:
        if result.error:
            reasons.append(f"candidate execution error: {result.example_id}")
        feedback = {item.key: item for item in result.feedback}
        for key in policy.required_feedback:
            item = feedback.get(key)
            if item is None:
                reasons.append(
                    f"missing required feedback: {key} for {result.example_id}"
                )
            elif item.error:
                reasons.append(
                    f"feedback error for {result.example_id}: {key}: {item.error}"
                )
    return tuple(reasons)


__all__ = [
    "build_feedback_evaluator",
    "build_hosted_target",
    "feedback_from_record",
    "run_hosted_evaluation",
]
