"""Scripted end-to-end flow fixture: real graph, real eval artifacts, real loader.

``install_scripted_steps`` replaces only the graph's step functions on
``llm_triage_eval.runtime.graph`` with deterministic per-example scripts, so
``run_graph_async`` still exercises the real LangGraph wiring, ``finalize``
policy, and trace-file writing without credentials, Postgres, or LLMs.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from llm_triage_eval.evaluation.contracts import (
    DatasetRef,
    ExampleResult,
    ExperimentSnapshot,
    FeedbackValue,
)
from llm_triage_eval.runtime import graph
from llm_triage_eval.runtime import nodes as runtime_nodes
from llm_triage_eval.runtime.prompts import resolve_prompt_set
from llm_triage_eval.runtime.schemas import RuntimeResources
from tests._fixtures import _dialogue_turn, _example, _hit

if TYPE_CHECKING:
    import pytest

    from llm_triage_eval.runtime.schemas import GraphState, Runtime

POD_CHUNK_ID = "kubernetes::pods-doc::2::sub::0"
DEPLOY_CHUNK_ID = "kubernetes::deploy-doc::4::sub::0"

ANSWER_EXAMPLE_ID = "kubernetes::flow-answer::turn_1"
CLARIFY_EXAMPLE_ID = "kubernetes::flow-clarify::turn_1"
ABSTAIN_EXAMPLE_ID = "kubernetes::flow-abstain::turn_1"

ANSWER_TEXT = "A Pod is the smallest deployable compute unit in Kubernetes."

CORPUS_HITS = [
    _hit(
        POD_CHUNK_ID,
        rank=1,
        doc_id="pods-doc",
        doc_title="Pods",
        section_id="2",
        section_title="What is a Pod",
        span_ids=["2"],
        text=ANSWER_TEXT,
        token_count=14,
        score=0.2,
    ),
    _hit(
        DEPLOY_CHUNK_ID,
        rank=2,
        doc_id="deploy-doc",
        doc_title="Deployments",
        section_id="4",
        section_title="Rollout status",
        span_ids=["4"],
        text="A Deployment rollout updates Pods gradually to a new revision.",
        token_count=12,
        score=0.35,
    ),
]

FLOW_EXAMPLES = [
    _example(
        ANSWER_EXAMPLE_ID,
        latest_user_utterance="What is a Kubernetes Pod?",
        target_turn=_dialogue_turn(utterance=ANSWER_TEXT),
        gold_doc_ids=["pods-doc"],
        gold_span_ids=["2"],
        expected_sources=["pods-doc"],
        acceptable_sources=["deploy-doc"],
        required_points=["deployable compute unit"],
        forbidden_claims=[],
        answer_type="definition",
    ),
    _example(
        CLARIFY_EXAMPLE_ID,
        latest_user_utterance="Why is my workload not ready?",
        target_turn=_dialogue_turn(utterance="Which Deployment is stuck?"),
        gold_doc_ids=["deploy-doc"],
        gold_span_ids=["4"],
        expected_sources=["deploy-doc"],
        acceptable_sources=["pods-doc"],
        required_points=["deployment ready"],
        forbidden_claims=[],
        answer_type="diagnosis",
    ),
    _example(
        ABSTAIN_EXAMPLE_ID,
        latest_user_utterance="How do I reset the cluster CA?",
        target_turn=_dialogue_turn(utterance="Rotate the cluster CA bundle."),
        gold_doc_ids=["pki-doc"],
        gold_span_ids=["pki-1"],
        expected_sources=["pki-doc"],
        acceptable_sources=[],
        required_points=["cluster ca rotation"],
        forbidden_claims=[],
        answer_type="abstain",
    ),
]

_SCRIPTS: dict[str, dict[str, Any]] = {
    ANSWER_EXAMPLE_ID: {
        "grades": [
            {
                "verdict": "sufficient",
                "reason": "Retrieved chunk answers the question.",
                "missing_information": [],
            }
        ],
        "response": {
            "decision": "answer",
            "response_text": ANSWER_TEXT,
            "citation_chunk_ids": [POD_CHUNK_ID],
            "confidence_label": "high",
        },
    },
    CLARIFY_EXAMPLE_ID: {
        "grades": [
            {
                "verdict": "partial",
                "reason": "Missing which Deployment is affected.",
                "missing_information": ["affected Deployment name"],
            },
            {
                "verdict": "partial",
                "reason": "Still missing the affected Deployment.",
                "missing_information": ["affected Deployment name"],
            },
        ],
        "refined_query": (
            "Why is my workload not ready?\nMissing condition: affected Deployment name"
        ),
        "non_answer": {
            "decision": "clarify",
            "response_text": "Which Deployment is not ready?",
            "citation_chunk_ids": [],
            "confidence_label": "low",
        },
    },
    ABSTAIN_EXAMPLE_ID: {
        "grades": [
            {
                "verdict": "insufficient",
                "reason": "No retrieved chunk covers CA rotation.",
                "missing_information": ["cluster CA rotation"],
            }
        ],
        "non_answer": {
            "decision": "abstain",
            "response_text": "I do not have documentation covering that.",
            "citation_chunk_ids": [],
            "confidence_label": "low",
        },
    },
}


_ACTIVE_SCRIPTS: dict[str, dict[str, Any]] = _SCRIPTS


def _script_for(state: GraphState) -> dict[str, Any]:
    return _ACTIVE_SCRIPTS[str(state.get("example_id"))]


def _route_query(*, state: GraphState, runtime: Runtime) -> dict[str, Any]:
    return {"intent": "document_query", "reason": "scripted flow"}


def _prepare_query(*, state: GraphState, runtime: Runtime) -> str:
    return str(state.get("latest_user_utterance") or "")


def _retrieve_docs(*, state: GraphState, runtime: Runtime) -> list[dict[str, Any]]:
    retrieve_error = _script_for(state).get("retrieve_error")
    if retrieve_error:
        raise RuntimeError(str(retrieve_error))
    return [dict(hit) for hit in CORPUS_HITS]


def _grade_evidence(*, state: GraphState, runtime: Runtime) -> dict[str, Any]:
    grades = _script_for(state)["grades"]
    attempt = min(int(state.get("retrieval_attempts", 1)), len(grades))
    return dict(grades[attempt - 1])


def _refine_query(*, state: GraphState, runtime: Runtime) -> str:
    return str(_script_for(state)["refined_query"])


def _generate_response(*, state: GraphState, runtime: Runtime) -> dict[str, Any]:
    return dict(_script_for(state)["response"])


def _resolve_without_answer(*, state: GraphState, runtime: Runtime) -> dict[str, Any]:
    return dict(_script_for(state)["non_answer"])


def _forbidden(*args: object, **kwargs: object) -> None:
    raise AssertionError("scripted flow must not build provider or network resources")


def install_scripted_steps(
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> None:
    if overrides:
        monkeypatch.setattr(
            _flow_module(),
            "_ACTIVE_SCRIPTS",
            {
                example_id: {**script, **overrides.get(example_id, {})}
                for example_id, script in _SCRIPTS.items()
            },
        )
    monkeypatch.setattr(graph, "route_query", _route_query)
    monkeypatch.setattr(graph, "prepare_query", _prepare_query)
    monkeypatch.setattr(graph, "retrieve_docs", _retrieve_docs)
    monkeypatch.setattr(graph, "grade_evidence", _grade_evidence)
    monkeypatch.setattr(graph, "refine_query", _refine_query)
    monkeypatch.setattr(graph, "generate_response", _generate_response)
    monkeypatch.setattr(graph, "resolve_without_answer", _resolve_without_answer)
    monkeypatch.setattr(runtime_nodes, "get_vectorstore", _forbidden)
    monkeypatch.setattr(runtime_nodes, "build_chat_model", _forbidden)
    # Hosted eval validates langsmith/* config; never let it build a client.
    monkeypatch.setattr(runtime_nodes, "build_observability", lambda config: None)


def _flow_module() -> Any:
    import sys

    return sys.modules[__name__]


def install_offline_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip shared resource setup for the scripted hosted flow."""
    from llm_triage_eval.evaluation import hosted

    async def fake_resolve(config: Any, **kwargs: Any) -> RuntimeResources:
        return RuntimeResources(
            vectorstore=None,
            keyword_retriever=None,
            chat_model=None,
            chunk_records_by_doc={},
            prompts=resolve_prompt_set(config.prompt_version),
        )

    monkeypatch.setattr(hosted, "resolve_runtime_resources_async", fake_resolve)


class ScriptedGateway:
    """In-process LangSmithGateway: runs the target and evaluators like aevaluate."""

    def __init__(self) -> None:
        self.datasets: dict[str, DatasetRef] = {}
        self.dataset_examples: dict[str, list[dict[str, Any]]] = {}
        self.experiments: list[ExperimentSnapshot] = []

    async def ping(self) -> None:
        return None

    async def get_dataset(self, name: str) -> DatasetRef | None:
        return self.datasets.get(name)

    async def create_dataset(self, **kwargs: Any) -> DatasetRef:
        dataset = DatasetRef(
            id=f"dataset-{len(self.datasets) + 1}",
            name=kwargs["name"],
            sha256=kwargs["metadata"]["dataset_sha256"],
        )
        self.datasets[dataset.name] = dataset
        self.dataset_examples[dataset.name] = list(kwargs["examples"])
        return dataset

    async def upsert_dataset_examples(
        self,
        dataset: DatasetRef,
        examples: list[dict[str, Any]],
    ) -> None:
        self.dataset_examples.setdefault(dataset.name, []).extend(examples)

    async def evaluate(
        self,
        *,
        target: Any,
        dataset_name: str,
        evaluators: list[Any],
        metadata: dict[str, Any],
        experiment_prefix: str,
        max_concurrency: int,
    ) -> ExperimentSnapshot:
        results: list[ExampleResult] = []
        for stored in self.dataset_examples[dataset_name]:
            example_id = str(stored["metadata"]["example_id"])
            run_id = f"{experiment_prefix}-{example_id}"
            try:
                outputs = await target(stored["inputs"])
            except Exception as exc:
                results.append(
                    ExampleResult(
                        example_id=example_id,
                        run_id=run_id,
                        inputs=stored["inputs"],
                        reference_outputs=stored["outputs"],
                        outputs={},
                        feedback=(),
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )
                continue
            feedback: list[FeedbackValue] = []
            run = SimpleNamespace(outputs=outputs)
            example = SimpleNamespace(inputs=stored["inputs"])
            for evaluator in evaluators:
                for item in await evaluator(run, example):
                    feedback.append(
                        FeedbackValue(
                            key=item["key"],
                            score=item.get("score"),
                            value=item.get("value"),
                            error=item.get("error"),
                        )
                    )
            results.append(
                ExampleResult(
                    example_id=example_id,
                    run_id=run_id,
                    inputs=stored["inputs"],
                    reference_outputs=stored["outputs"],
                    outputs=outputs,
                    feedback=tuple(feedback),
                )
            )
        experiment = ExperimentSnapshot(
            id=f"experiment-{len(self.experiments) + 1}",
            name=experiment_prefix,
            dataset=self.datasets[dataset_name],
            metadata=dict(metadata),
            results=tuple(results),
        )
        self.experiments.append(experiment)
        return experiment

    async def read_experiment(self, experiment_id: str) -> ExperimentSnapshot:
        return next(item for item in self.experiments if item.id == experiment_id)

    async def list_experiments(self, dataset_id: str) -> tuple[ExperimentSnapshot, ...]:
        return tuple(item for item in self.experiments if item.dataset.id == dataset_id)

    async def update_experiment_metadata(
        self, experiment_id: str, metadata: dict[str, Any]
    ) -> ExperimentSnapshot:
        experiment = await self.read_experiment(experiment_id)
        updated = replace(experiment, metadata=dict(metadata))
        self.experiments[self.experiments.index(experiment)] = updated
        return updated

    async def list_trace_records(
        self, experiment_id: str
    ) -> tuple[dict[str, Any], ...]:
        return ()


def hosted_config(make_runtime_config: Any, project_root: Any) -> Any:
    """RuntimeConfig that passes hosted-eval validation without real providers."""
    corpus_dir = project_root / "corpus"
    corpus_dir.mkdir(exist_ok=True)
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
