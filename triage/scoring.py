"""Score one run: the diagnosis against the answer key, evidence, and usage."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from triage.kinds import canonical_kind
from triage.result import Evidence, Score

if TYPE_CHECKING:
    from triage.scenario import Scenario


def normalize_object(target: str) -> str:
    """Reduce `kind/name` to one spelling, so `configmaps/x` equals `configmap/x`.

    The answer is the same object either way. Without this, a plural or
    abbreviated kind scored a correct diagnosis as wrong.
    """
    kind, separator, name = target.strip().lower().partition("/")
    return f"{canonical_kind(kind)}{separator}{name}"


def score_diagnosis(diagnosis: dict[str, Any] | None, scenario: Scenario) -> Score:
    """Exact match against the answer key. No diagnosis counts as incorrect."""
    expected = scenario.expected
    answer = diagnosis or {}
    status = answer.get("status") == expected.status
    if expected.status != "fault_found":
        return Score(status=status, correct=status)
    accepted = {normalize_object(obj) for obj in expected.objects}
    category = answer.get("category") == expected.category
    named = normalize_object(str(answer.get("object", ""))) in accepted
    return Score(
        status=status,
        category=category,
        object=named,
        correct=status and category and named,
    )


def evidence_validity(
    diagnosis: dict[str, Any] | None, records: list[dict[str, Any]]
) -> Evidence:
    """Count evidence quotes that appear verbatim in a tool result the agent saw."""
    # Checked one result at a time: joined text would also match a quote that
    # starts in one result and ends in the next.
    seen = [record["result"] for record in records if record["type"] == "tool_result"]
    quotes = [
        str(item.get("quote", ""))
        for item in (diagnosis or {}).get("evidence") or []
        if isinstance(item, dict)
    ]
    return Evidence(
        quotes=len(quotes),
        verbatim=sum(
            1 for quote in quotes if quote and any(quote in result for result in seen)
        ),
    )


def usage(records: list[dict[str, Any]]) -> dict[str, Any]:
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
