"""Hand-written tool-calling loop over an OpenAI-compatible chat API."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from collections.abc import Callable

CATEGORIES = [
    "image_pull",
    "crash_loop",
    "scheduling",
    "rollout",
    "service_dns",
    "storage",
]

SYSTEM_PROMPT = """You are an on-call engineer diagnosing one incident in a single Kubernetes namespace.

Investigate with the tools. They are read-only and scoped to the incident namespace.
Find the root cause, not only the symptom. Base every claim on tool output you have seen.
When you have enough evidence, or you can't make progress, call submit_diagnosis exactly once.

Rules for the proposed fix:
- It is a patch a human will review. You can't apply anything yourself.
- Never delete resources, change replica counts, or change probes unless the probe is the fault.
- Use status "no_fault" if nothing is broken, and "unknown" if the evidence doesn't support a diagnosis."""

SUBMIT_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "submit_diagnosis",
        "description": "Submit the final diagnosis and proposed fix. Ends the investigation.",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["fault_found", "no_fault", "unknown"],
                },
                "category": {"type": "string", "enum": CATEGORIES},
                "object": {
                    "type": "string",
                    "description": "The faulty object as kind/name, for example deployment/checkout.",
                },
                "evidence": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "source": {
                                "type": "string",
                                "enum": ["cluster", "runbook"],
                            },
                            "ref": {"type": "string"},
                            "quote": {
                                "type": "string",
                                "description": "Text copied exactly from a tool result.",
                            },
                        },
                        "required": ["source", "ref", "quote"],
                    },
                },
                "proposed_fix": {
                    "type": "object",
                    "properties": {
                        "description": {"type": "string"},
                        "patches": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "target": {
                                        "type": "string",
                                        "description": "kind/name of the object to patch.",
                                    },
                                    "patch": {
                                        "type": "string",
                                        "description": "A JSON strategic merge patch.",
                                    },
                                },
                                "required": ["target", "patch"],
                            },
                        },
                    },
                    "required": ["description", "patches"],
                },
            },
            "required": ["status", "evidence"],
        },
    },
}


MAX_INVALID_SUBMISSIONS = 2
MODEL_ATTEMPTS = 3
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
RETRY_DELAY_SECONDS = 3


def submission_error(arguments: Any) -> str | None:
    """Explain what is wrong with a submitted diagnosis, or None if it is usable.

    Models sometimes submit empty arguments when forced to answer. Rejecting
    those gives the model a chance to repair the answer instead of scoring noise.
    """
    if not isinstance(arguments, dict):
        return "arguments must be a JSON object"
    status = arguments.get("status")
    if status not in {"fault_found", "no_fault", "unknown"}:
        return "status is required and must be fault_found, no_fault or unknown"
    if status == "fault_found":
        if arguments.get("category") not in CATEGORIES:
            return f"category is required and must be one of {', '.join(CATEGORIES)}"
        if not str(arguments.get("object") or "").strip():
            return "object is required as kind/name"
    return None


@dataclass(frozen=True)
class AgentRun:
    """What one investigation produced."""

    diagnosis: dict[str, Any] | None
    tool_calls: int
    budget_exhausted: bool


def _call_model(
    http: httpx.Client,
    base_url: str,
    api_key: str,
    body: dict[str, Any],
    step: int,
    trace: Callable[[dict[str, Any]], None],
) -> dict[str, Any] | None:
    """Send one chat request and trace it. Returns the message, or None on error."""
    started = time.monotonic()
    response: httpx.Response | None = None
    error = ""
    for attempt in range(MODEL_ATTEMPTS):
        try:
            response = http.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=body,
            )
        except httpx.HTTPError as exc:
            response, error = None, type(exc).__name__
        if response is not None and response.status_code not in RETRY_STATUSES:
            break
        if attempt + 1 < MODEL_ATTEMPTS:
            time.sleep(RETRY_DELAY_SECONDS * (attempt + 1))
    latency = round(time.monotonic() - started, 2)
    if response is None or response.status_code != 200:
        trace(
            {
                "type": "model_error",
                "step": step,
                "status": response.status_code if response is not None else None,
                "body": response.text[:1000] if response is not None else error,
            }
        )
        return None
    payload = response.json()
    if "choices" not in payload:
        trace({"type": "model_error", "step": step, "body": payload})
        return None
    message: dict[str, Any] = payload["choices"][0]["message"]
    trace(
        {
            "type": "model_message",
            "step": step,
            "content": message.get("content"),
            "tool_calls": message.get("tool_calls"),
            "usage": payload.get("usage"),
            "provider": payload.get("provider"),
            "latency_seconds": latency,
        }
    )
    return message


def _request_body(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    forced: bool,
    provider: str | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "temperature": 0,
    }
    if provider:
        # Pin one upstream provider, so routing can't change between calls.
        body["provider"] = {"order": [provider], "allow_fallbacks": False}
    if forced:
        body["tool_choice"] = {
            "type": "function",
            "function": {"name": "submit_diagnosis"},
        }
    return body


def run_agent(
    *,
    report: str,
    namespace: str,
    tool_schemas: list[dict[str, Any]],
    call_tool: Callable[[str, dict[str, Any]], str],
    model: str,
    api_key: str,
    base_url: str,
    trace: Callable[[dict[str, Any]], None],
    max_tool_calls: int = 15,
    timeout_seconds: float = 120.0,
    provider: str | None = None,
) -> AgentRun:
    """Investigate until the model submits a diagnosis or the budget runs out.

    The diagnosis is None if the model never submitted one.
    """
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Namespace: {namespace}\nReport: {report}\n"
                f"You have at most {max_tool_calls} tool calls before you must submit."
            ),
        },
    ]
    tools = [*tool_schemas, SUBMIT_SCHEMA]
    tool_calls_used = 0
    forced = False
    exhausted = False
    invalid_submissions = 0

    with httpx.Client(timeout=timeout_seconds) as http:
        # Extra turns after the budget is spent, to force and repair a submission.
        for step in range(max_tool_calls + 3 + MAX_INVALID_SUBMISSIONS):
            body = _request_body(model, messages, tools, forced, provider)
            message = _call_model(http, base_url, api_key, body, step, trace)
            if message is None:
                return AgentRun(None, tool_calls_used, exhausted)
            assistant: dict[str, Any] = {
                "role": "assistant",
                "content": message.get("content") or "",
            }
            calls = message.get("tool_calls") or []
            if calls:
                assistant["tool_calls"] = calls
            messages.append(assistant)

            if not calls:
                if forced:
                    return AgentRun(None, tool_calls_used, exhausted)
                forced = True
                messages.append(
                    {
                        "role": "user",
                        "content": "Call submit_diagnosis now with your conclusion.",
                    }
                )
                continue

            for call in calls:
                name = call["function"]["name"]
                try:
                    arguments = json.loads(call["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    arguments = None
                if name == "submit_diagnosis":
                    problem = submission_error(arguments)
                    if problem is None:
                        trace(
                            {"type": "diagnosis", "step": step, "diagnosis": arguments}
                        )
                        return AgentRun(arguments, tool_calls_used, exhausted)
                    invalid_submissions += 1
                    if invalid_submissions > MAX_INVALID_SUBMISSIONS:
                        return AgentRun(None, tool_calls_used, exhausted)
                    forced = True
                    result = f"error: {problem}. Call submit_diagnosis again."
                elif arguments is None:
                    result = "error: arguments were not valid JSON"
                elif tool_calls_used >= max_tool_calls:
                    result = "error: tool budget exhausted, call submit_diagnosis"
                else:
                    tool_calls_used += 1
                    result = call_tool(name, arguments)
                trace(
                    {
                        "type": "tool_result",
                        "step": step,
                        "tool": name,
                        "arguments": arguments,
                        "result": result,
                    }
                )
                messages.append(
                    {"role": "tool", "tool_call_id": call["id"], "content": result}
                )
            if tool_calls_used >= max_tool_calls:
                forced = True
                exhausted = True
    return AgentRun(None, tool_calls_used, exhausted)
