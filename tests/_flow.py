"""Scripted end-to-end flow fixture: real graph, real eval artifacts, real loader.

``install_scripted_steps`` replaces only the graph's step functions on
``support_graph.runtime.graph`` with deterministic per-example scripts, so
``run_graph_async`` still exercises the real LangGraph wiring, ``finalize``
policy, and trace-file writing without credentials, Postgres, or LLMs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from support_graph.runtime import graph
from support_graph.runtime import nodes as runtime_nodes
from tests._fixtures import _dialogue_turn, _example, _hit

if TYPE_CHECKING:
    import pytest

    from support_graph.runtime.schemas import GraphState, Runtime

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
    ),
    _example(
        CLARIFY_EXAMPLE_ID,
        latest_user_utterance="Why is my workload not ready?",
        target_turn=_dialogue_turn(utterance="Which Deployment is stuck?"),
        gold_doc_ids=["deploy-doc"],
    ),
    _example(
        ABSTAIN_EXAMPLE_ID,
        latest_user_utterance="How do I reset the cluster CA?",
        target_turn=_dialogue_turn(utterance="Rotate the cluster CA bundle."),
        gold_doc_ids=["pki-doc"],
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


def _script_for(state: GraphState) -> dict[str, Any]:
    return _SCRIPTS[str(state.get("example_id"))]


def _route_query(*, state: GraphState, runtime: Runtime) -> dict[str, Any]:
    return {"intent": "document_query", "reason": "scripted flow"}


def _prepare_query(*, state: GraphState, runtime: Runtime) -> str:
    return str(state.get("latest_user_utterance") or "")


def _retrieve_docs(*, state: GraphState, runtime: Runtime) -> list[dict[str, Any]]:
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


def install_scripted_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(graph, "route_query", _route_query)
    monkeypatch.setattr(graph, "prepare_query", _prepare_query)
    monkeypatch.setattr(graph, "retrieve_docs", _retrieve_docs)
    monkeypatch.setattr(graph, "grade_evidence", _grade_evidence)
    monkeypatch.setattr(graph, "refine_query", _refine_query)
    monkeypatch.setattr(graph, "generate_response", _generate_response)
    monkeypatch.setattr(graph, "resolve_without_answer", _resolve_without_answer)
    monkeypatch.setattr(runtime_nodes, "get_vectorstore", _forbidden)
    monkeypatch.setattr(runtime_nodes, "build_chat_model", _forbidden)
