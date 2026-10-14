"""End-to-end flow: real run_graph_async -> real eval artifacts -> real loader."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest

from support_graph.evaluation.evaluate import evaluate_examples_async
from support_graph.runtime.graph import run_graph_async
from support_graph.ui.loaders import WorkbenchArtifactLoader
from tests._flow import (
    ABSTAIN_EXAMPLE_ID,
    ANSWER_EXAMPLE_ID,
    CLARIFY_EXAMPLE_ID,
    FLOW_EXAMPLES,
    POD_CHUNK_ID,
    install_scripted_steps,
)

EXPECTED_DECISIONS = {
    ANSWER_EXAMPLE_ID: "answer",
    CLARIFY_EXAMPLE_ID: "clarify",
    ABSTAIN_EXAMPLE_ID: "abstain",
}


def test_eval_flow_runs_real_graph_and_loads_in_workbench(
    monkeypatch,
    tmp_path: Path,
    make_settings,
    make_runtime_config,
) -> None:
    install_scripted_steps(monkeypatch)
    settings = make_settings(project_root=tmp_path)

    result = asyncio.run(
        evaluate_examples_async(
            FLOW_EXAMPLES,
            settings=settings,
            domain="kubernetes",
            split="validation",
            subset_name="flow",
            config=make_runtime_config(neighbor_expansion=False),
            run_graph_func=run_graph_async,
            now=datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC),
        )
    )

    run_id = result["run_id"]
    predictions = {record["example_id"]: record for record in result["predictions"]}
    for example_id, decision in EXPECTED_DECISIONS.items():
        assert predictions[example_id]["decision"] == decision
    clarify_path = predictions[CLARIFY_EXAMPLE_ID]["trace_summary"]["graph_path"]
    assert "refine_query" in clarify_path

    answer = predictions[ANSWER_EXAMPLE_ID]
    assert answer["citations"][0]["chunk_id"] == POD_CHUNK_ID
    assert answer["metrics"]["doc_recall_at_1"] == pytest.approx(1.0)

    traces_dir = Path(result["output_dir"]) / "traces"
    assert len(list(traces_dir.glob("*.jsonl"))) == len(FLOW_EXAMPLES)

    loader = WorkbenchArtifactLoader(settings)
    assert run_id in [item.run_id for item in loader.list_eval_runs().items]
    assert loader.load_eval_run(run_id).summary.run_id == run_id
    for example_id, decision in EXPECTED_DECISIONS.items():
        detail = loader.load_eval_example(run_id, example_id)
        assert detail.prediction.decision == decision
        assert detail.trace_events
        assert detail.trace_summary.decision == decision
