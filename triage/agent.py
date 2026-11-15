"""Hand-written tool-calling loop over an OpenAI-compatible chat API."""

from __future__ import annotations

import json
import time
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
                            "source": {"type": "string", "enum": ["cluster"]},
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
) -> dict[str, Any] | None:
    """Investigate until the model submits a diagnosis or the budget runs out.

    Returns the submitted diagnosis, or None if the model never submitted one.
    """
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Namespace: {namespace}\nReport: {report}"},
    ]
    tools = [*tool_schemas, SUBMIT_SCHEMA]
    tool_calls_used = 0
    forced = False

    with httpx.Client(timeout=timeout_seconds) as http:
        # One extra turn after the budget is spent, to force a submission.
        for step in range(max_tool_calls + 3):
            body: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "tools": tools,
                "temperature": 0,
            }
            if forced:
                body["tool_choice"] = {
                    "type": "function",
                    "function": {"name": "submit_diagnosis"},
                }
            started = time.monotonic()
            response = http.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=body,
            )
            latency = round(time.monotonic() - started, 2)
            if response.status_code != 200:
                trace(
                    {
                        "type": "model_error",
                        "step": step,
                        "status": response.status_code,
                        "body": response.text[:1000],
                    }
                )
                return None
            payload = response.json()
            if "choices" not in payload:
                trace({"type": "model_error", "step": step, "body": payload})
                return None
            message = payload["choices"][0]["message"]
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
                    return None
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
                    trace({"type": "diagnosis", "step": step, "diagnosis": arguments})
                    return arguments
                if arguments is None:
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
    return None
