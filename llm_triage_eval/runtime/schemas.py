"""Runtime schemas and internal payload metadata."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, TypedDict, cast

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from pathlib import Path

    from langchain_community.retrievers import BM25Retriever

    from llm_triage_eval.config.runtime import RuntimeConfig
    from llm_triage_eval.runtime.observability import Observability
    from llm_triage_eval.runtime.prompts import PromptSet

Decision = Literal["answer", "clarify", "abstain"]
Intent = Literal["chitchat", "document_query"]
EvidenceVerdict = Literal["sufficient", "partial", "insufficient"]
ResponseConfidence = Literal["high", "medium", "low"]
FallbackConfidence = Literal["medium", "low"]
GraphStreamEventKind = Literal[
    "query_ready",
    "query_refined",
    "retrieval_complete",
    "evidence_graded",
    "response_started",
    "response_delta",
    "response_completed",
    "fallback",
    "error",
]

_FALLBACK_KEY: Literal["_fallback"] = "_fallback"


class EvidenceGradeModel(BaseModel):
    verdict: EvidenceVerdict
    reason: str
    missing_information: list[str] = Field(default_factory=list)


class RouteModel(BaseModel):
    intent: Intent
    reason: str


class ResponseModel(BaseModel):
    decision: Decision
    response_text: str
    citation_chunk_ids: list[str] = Field(default_factory=list)
    confidence_label: ResponseConfidence


class FallbackResponseModel(BaseModel):
    decision: Literal["clarify", "abstain"]
    response_text: str
    citation_chunk_ids: list[str] = Field(default_factory=list)
    confidence_label: FallbackConfidence


class FallbackTrace(TypedDict, total=False):
    used: bool
    node: str
    mode: Literal["heuristic"]
    exception_type: str
    error: str


class _GraphEventBase(TypedDict):
    node: str
    run_id: str
    example_id: str | None


class QueryReadyEvent(_GraphEventBase):
    kind: Literal["query_ready"]
    query: str
    query_context: dict[str, Any]


class QueryRefinedEvent(_GraphEventBase):
    kind: Literal["query_refined"]
    refined_query: str


class RetrievalCompleteEvent(_GraphEventBase):
    kind: Literal["retrieval_complete"]
    retrieval_attempts: int
    retrieval_ranked_chunks: list[dict[str, Any]]
    retrieved_chunks: list[dict[str, Any]]


class EvidenceGradedEvent(_GraphEventBase):
    kind: Literal["evidence_graded"]
    evidence_grade: dict[str, Any]


class ResponseStartedEvent(_GraphEventBase):
    kind: Literal["response_started"]
    decision: Decision | None


class ResponseDeltaEvent(_GraphEventBase):
    kind: Literal["response_delta"]
    delta: str


class ResponseCompletedEvent(_GraphEventBase):
    kind: Literal["response_completed"]
    decision: Decision | None
    response_text: str | None
    citations: list[dict[str, Any]]
    confidence_label: str | None
    trace_summary: dict[str, Any]


class FallbackEvent(_GraphEventBase):
    kind: Literal["fallback"]
    fallback: FallbackTrace


class ErrorEvent(_GraphEventBase):
    kind: Literal["error"]
    error: str
    exception_type: str


GraphStreamEvent = (
    QueryReadyEvent
    | QueryRefinedEvent
    | RetrievalCompleteEvent
    | EvidenceGradedEvent
    | ResponseStartedEvent
    | ResponseDeltaEvent
    | ResponseCompletedEvent
    | FallbackEvent
    | ErrorEvent
)

GraphEventSink = Callable[[GraphStreamEvent], Awaitable[None] | None]


class GraphState(TypedDict, total=False):
    example: dict[str, Any]
    example_id: str | None
    domain: str
    conversation: list[dict[str, Any]]
    latest_user_turn_id: int | None
    latest_user_utterance: str | None
    query_context: dict[str, Any]
    query: str
    refined_query: str
    retrieval_ranked_chunks: list[dict[str, Any]]
    retrieved_chunks: list[dict[str, Any]]
    retrieval_attempts: int
    evidence_grade: dict[str, Any]
    decision: Decision | None
    response_text: str | None
    citations: list[dict[str, Any]]
    confidence_label: str | None
    graph_path: list[str]
    final_query: str
    run_id: str
    max_attempts: int
    intent: Intent
    response_payload: dict[str, Any]
    final_output: dict[str, Any]
    experiment_options: dict[str, Any]
    fallback_events: list[FallbackTrace]
    total_latency_ms: float


@dataclass(slots=True)
class Runtime:
    config: RuntimeConfig
    vectorstore: Any
    keyword_retriever: BM25Retriever | None
    chat_model: Any
    chunk_records_by_doc: dict[str, list[dict[str, Any]]]
    prompts: PromptSet
    trace_path: Path
    run_id: str
    event_sink: GraphEventSink | None = None
    stream_responses: bool = False
    observability: Observability | None = None


@dataclass(slots=True)
class RuntimeResources:
    vectorstore: Any
    keyword_retriever: BM25Retriever | None
    chat_model: Any
    chunk_records_by_doc: dict[str, list[dict[str, Any]]]
    prompts: PromptSet


def attach_fallback_metadata(
    payload: dict[str, Any],
    *,
    node: str,
    exc: Exception,
) -> dict[str, Any]:
    message = str(exc).strip()
    return {
        **payload,
        _FALLBACK_KEY: {
            "used": True,
            "node": node,
            "mode": "heuristic",
            "exception_type": type(exc).__name__,
            "error": message or repr(exc),
        },
    }


def fallback_metadata(payload: dict[str, Any]) -> FallbackTrace | None:
    raw = payload.get(_FALLBACK_KEY)
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError("Fallback metadata must be a dict.")
    return cast("FallbackTrace", dict(raw))


def strip_internal_fields(payload: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if key != _FALLBACK_KEY}


__all__ = [
    "Decision",
    "ErrorEvent",
    "EvidenceGradeModel",
    "EvidenceGradedEvent",
    "EvidenceVerdict",
    "FallbackConfidence",
    "FallbackEvent",
    "FallbackResponseModel",
    "FallbackTrace",
    "GraphEventSink",
    "GraphState",
    "GraphStreamEvent",
    "GraphStreamEventKind",
    "Intent",
    "QueryReadyEvent",
    "QueryRefinedEvent",
    "ResponseCompletedEvent",
    "ResponseConfidence",
    "ResponseDeltaEvent",
    "ResponseModel",
    "ResponseStartedEvent",
    "RetrievalCompleteEvent",
    "RouteModel",
    "Runtime",
    "RuntimeResources",
    "attach_fallback_metadata",
    "fallback_metadata",
    "strip_internal_fields",
]
