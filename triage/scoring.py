"""Score one run: the diagnosis against the answer key, evidence, and usage."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from triage.kinds import canonical_kind
from triage.result import Evidence, OtherFindings, Score

if TYPE_CHECKING:
    from triage.scenario import Scenario


def normalize_object(target: str) -> str:
    """Reduce `kind/name` to one spelling, so `configmaps/x` equals `configmap/x`.

    The answer is the same object either way. Without this, a plural or
    abbreviated kind scored a correct diagnosis as wrong.
    """
    kind, separator, name = target.strip().lower().partition("/")
    return f"{canonical_kind(kind)}{separator}{name}"


def score_other_findings(
    diagnosis: dict[str, Any] | None, scenario: Scenario
) -> OtherFindings:
    """Compare the objects a run reported as unrelated with the planted faults.

    A report of the incident's own object is not counted against the run.
    Malformed items are ignored and repeated objects count once.
    """
    planted = {normalize_object(obj) for obj in scenario.unrelated_faults}
    incident = {normalize_object(obj) for obj in scenario.expected.objects}
    items = (diagnosis or {}).get("other_findings")
    reported: set[str] = set()
    for item in items if isinstance(items, list) else []:
        target = item.get("object") if isinstance(item, dict) else None
        if isinstance(target, str) and target.strip():
            reported.add(normalize_object(target))
    return OtherFindings(
        expected=len(planted),
        reported=len(reported),
        found=len(reported & planted),
        unmatched=len(reported - planted - incident),
    )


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
    seen = "\n".join(
        record["result"] for record in records if record["type"] == "tool_result"
    )
    quotes = [
        str(item.get("quote", ""))
        for item in (diagnosis or {}).get("evidence") or []
        if isinstance(item, dict)
    ]
    return Evidence(
        quotes=len(quotes),
        verbatim=sum(1 for quote in quotes if quote and quote in seen),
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
