"""End-to-end flow: real run_graph_async -> real hosted eval -> real loader."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from support_graph.artifacts import EVAL_RUN_REQUIRED_FILES, eval_run_artifacts
from support_graph.evaluation.hosted import run_hosted_evaluation
from support_graph.evaluation.metadata import GitState
from support_graph.evaluation.policy import load_policy
from support_graph.runtime.graph import run_graph_async
from support_graph.ui.loaders import WorkbenchArtifactLoader
from tests._flow import (
    ABSTAIN_EXAMPLE_ID,
    ANSWER_EXAMPLE_ID,
    CLARIFY_EXAMPLE_ID,
    FLOW_EXAMPLES,
    POD_CHUNK_ID,
    ScriptedGateway,
    install_offline_runtime,
    install_scripted_steps,
)

if TYPE_CHECKING:
    from support_graph.evaluation.contracts import HostedEvaluation

EXPECTED_DECISIONS = {
    ANSWER_EXAMPLE_ID: "answer",
    CLARIFY_EXAMPLE_ID: "clarify",
    ABSTAIN_EXAMPLE_ID: "abstain",
}

PARTIAL_GRADE = {
    "verdict": "partial",
    "reason": "Missing which part of the object is affected.",
    "missing_information": ["affected area"],
}


def _hosted_config(make_runtime_config, tmp_path: Path):
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    (corpus_dir / "manifest.json").write_text("{}\n", encoding="utf-8")
    chunks = corpus_dir / "chunks.jsonl"
    chunks.write_text("{}\n", encoding="utf-8")
    return make_runtime_config(
        postgres_dsn="postgresql://unused",
        chat_model="chat-model",
        embedding_model="embed-model",
        openrouter_api_key="or-key",
        langsmith_tracing_enabled=True,
        langsmith_api_key="ls-key",
        langsmith_project="support-graph",
        chunk_artifact_path=chunks,
        neighbor_expansion=False,
    )


def _run_flow_eval(
    settings,
    config,
    *,
    policy,
    run_id: str,
    baseline=None,
) -> tuple[HostedEvaluation, Path]:
    artifacts = eval_run_artifacts(settings.paths.project_root, run_id)
    hosted = asyncio.run(
        run_hosted_evaluation(
            gateway=ScriptedGateway(),
            examples=[dict(example) for example in FLOW_EXAMPLES],
            config=config,
            domain="kubernetes",
            subset="smoke",
            policy=policy,
            corpus_ref="test",
            corpus_manifest_path=config.chunk_artifact_path.parent / "manifest.json",
            git_state=GitState(sha="test", dirty=False),
            run_graph_func=run_graph_async,
            baseline=baseline,
            artifacts=artifacts,
            project_root=settings.paths.project_root,
            split="validation",
        )
    )
    return hosted, artifacts.output_dir


def _read_predictions(output_dir: Path) -> dict[str, dict[str, Any]]:
    return {
        record["example_id"]: record
        for record in map(
            json.loads,
            (output_dir / "predictions.jsonl").read_text().splitlines(),
        )
    }


def _smoke_policy() -> Any:
    repo_root = Path(__file__).resolve().parents[2]
    return load_policy(repo_root / "data/eval_policies/kubernetes/smoke.toml")


def test_eval_flow_passed_run_writes_artifacts_and_loads_in_workbench(
    monkeypatch,
    tmp_path: Path,
    make_settings,
    make_runtime_config,
) -> None:
    install_scripted_steps(monkeypatch)
    install_offline_runtime(monkeypatch)
    settings = make_settings(project_root=tmp_path)
    config = _hosted_config(make_runtime_config, tmp_path)
    policy = _smoke_policy()

    baseline_hosted, _ = _run_flow_eval(
        settings, config, policy=policy, run_id="flow-baseline"
    )
    hosted, output_dir = _run_flow_eval(
        settings,
        config,
        policy=policy,
        run_id="flow-candidate",
        baseline=baseline_hosted.experiment,
    )

    assert hosted.gate.status == "passed"
    assert hosted.output_dir == output_dir
    for name in EVAL_RUN_REQUIRED_FILES:
        assert (output_dir / name).exists(), name
    manifest = json.loads((output_dir / "manifest.json").read_text())
    assert manifest["gate"]["status"] == "passed"
    assert manifest["langsmith"]["experiment_id"] == hosted.experiment.id
    summary = (output_dir / "summary.md").read_text()
    assert "Status: passed" in summary

    predictions = _read_predictions(output_dir)
    for example_id, decision in EXPECTED_DECISIONS.items():
        assert predictions[example_id]["decision"] == decision
    clarify_path = predictions[CLARIFY_EXAMPLE_ID]["trace_summary"]["graph_path"]
    assert "refine_query" in clarify_path
    answer = predictions[ANSWER_EXAMPLE_ID]
    assert answer["citations"][0]["chunk_id"] == POD_CHUNK_ID
    assert answer["metrics"]["doc_recall_at_1"] == pytest.approx(1.0)
    assert len(list((output_dir / "traces").glob("*.jsonl"))) == len(FLOW_EXAMPLES)

    loader = WorkbenchArtifactLoader(settings)
    run_id = "flow-candidate"
    assert run_id in [item.run_id for item in loader.list_eval_runs().items]
    assert loader.load_eval_run(run_id).summary.run_id == run_id
    for example_id, decision in EXPECTED_DECISIONS.items():
        detail = loader.load_eval_example(run_id, example_id)
        assert detail.prediction.decision == decision
        assert detail.trace_events
        assert detail.trace_summary.decision == decision


def test_eval_flow_regressed_gate_marks_worsened_example(
    monkeypatch,
    tmp_path: Path,
    make_settings,
    make_runtime_config,
) -> None:
    install_scripted_steps(monkeypatch)
    install_offline_runtime(monkeypatch)
    settings = make_settings(project_root=tmp_path)
    config = _hosted_config(make_runtime_config, tmp_path)
    policy = _smoke_policy()

    baseline_hosted, _ = _run_flow_eval(
        settings, config, policy=policy, run_id="flow-regress-baseline"
    )

    # Drive the answer example through the partial/partial + clarify path.
    install_scripted_steps(
        monkeypatch,
        overrides={
            ANSWER_EXAMPLE_ID: {
                "grades": [dict(PARTIAL_GRADE), dict(PARTIAL_GRADE)],
                "refined_query": "What is a Kubernetes Pod?\nMissing: affected area",
                "non_answer": {
                    "decision": "clarify",
                    "response_text": "Which Pod behavior do you need?",
                    "citation_chunk_ids": [],
                    "confidence_label": "low",
                },
            }
        },
    )

    hosted, output_dir = _run_flow_eval(
        settings,
        config,
        policy=policy,
        run_id="flow-regress-candidate",
        baseline=baseline_hosted.experiment,
    )

    assert hosted.gate.status == "regressed"
    regressed_ids = {
        example_id
        for delta in hosted.gate.deltas
        for example_id in delta.regressed_example_ids
    }
    assert ANSWER_EXAMPLE_ID in regressed_ids
    manifest = json.loads((output_dir / "manifest.json").read_text())
    assert manifest["gate"]["status"] == "regressed"
    summary = (output_dir / "summary.md").read_text()
    assert ANSWER_EXAMPLE_ID in summary
    assert "Status: regressed" in summary
    assert _read_predictions(output_dir)[ANSWER_EXAMPLE_ID]["decision"] == "clarify"


def test_eval_flow_invalid_gate_records_execution_error(
    monkeypatch,
    tmp_path: Path,
    make_settings,
    make_runtime_config,
) -> None:
    install_scripted_steps(
        monkeypatch,
        overrides={CLARIFY_EXAMPLE_ID: {"retrieve_error": "vectorstore unreachable"}},
    )
    install_offline_runtime(monkeypatch)
    settings = make_settings(project_root=tmp_path)
    config = _hosted_config(make_runtime_config, tmp_path)

    hosted, output_dir = _run_flow_eval(
        settings, config, policy=_smoke_policy(), run_id="flow-invalid"
    )

    assert hosted.gate.status == "invalid"
    assert f"candidate execution error: {CLARIFY_EXAMPLE_ID}" in hosted.gate.reasons

    predictions = _read_predictions(output_dir)
    error_record = predictions[CLARIFY_EXAMPLE_ID]
    assert error_record["failure_label"] == "runtime_error"
    assert error_record["runtime_error"]["error"] == (
        "RuntimeError: vectorstore unreachable"
    )
    assert predictions[ANSWER_EXAMPLE_ID]["decision"] == "answer"
    assert predictions[ABSTAIN_EXAMPLE_ID]["decision"] == "abstain"

    trace_events = [
        json.loads(line)
        for line in (output_dir / "traces" / "kubernetes-flow-clarify-turn-1.jsonl")
        .read_text()
        .splitlines()
    ]
    assert any(event.get("kind") == "error" for event in trace_events)

    loader = WorkbenchArtifactLoader(settings)
    detail = loader.load_eval_example("flow-invalid", CLARIFY_EXAMPLE_ID)
    assert detail.prediction.failure_label == "runtime_error"
