"""Score one run: the diagnosis against the answer key, evidence, and usage."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from triage.scenario import Scenario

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
