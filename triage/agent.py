"""Hand-written tool-calling loop over an OpenAI-compatible chat API."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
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
- If you see something else broken that is not part of this incident, list it in other_findings and leave it out of the proposed fix.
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
                                "enum": ["cluster", "runbook", "docs"],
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
                "other_findings": {
                    "type": "array",
                    "description": "Other broken objects you noticed that are unrelated to this incident. They are reported, never fixed.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "object": {"type": "string", "description": "kind/name"},
                            "summary": {"type": "string"},
                        },
                        "required": ["object", "summary"],
                    },
                },
            },
            "required": ["status", "evidence"],
        },
    },
}


MAX_INVALID_SUBMISSIONS = 2
MODEL_ATTEMPTS = 3
MAX_NUDGES = 2
# Off by default. In an A/B on two scenarios, warning the model that three
# calls were left lowered accuracy (see the wiki's incident triage decisions).
BUDGET_WARNING_AT = 0
MAX_OUTPUT_TOKENS = 4000
TEXT_FALLBACK_PROMPT = (
    "Your submit_diagnosis calls had no usable arguments. Reply with one JSON object "
    "and nothing else, using these keys: status (fault_found, no_fault or unknown), "
    "category, object (kind/name), evidence (a list of {source, ref, quote}), "
    "proposed_fix ({description, patches: [{target, patch}]}) and optionally "
    "other_findings (a list of {object, summary} for unrelated broken objects). "
    "Leave out category, object and proposed_fix unless status is fault_found."
)
FINAL_PROMPT = (
    "Stop investigating and call submit_diagnosis now. Fill in status, and for a "
    "fault also category, object, evidence and proposed_fix, from what you have "
    'already seen. Use status "unknown" if the evidence does not support a diagnosis.'
)
# Statuses that mean the endpoint is busy or down. Any 5xx counts, including
# Cloudflare's 520 to 524, so an outage is never scored as a failed run.
RETRY_STATUSES = {408, 429}


def _retryable(response: httpx.Response | None) -> bool:
    if response is None:
        return True
    return response.status_code in RETRY_STATUSES or response.status_code >= 500


RETRY_DELAY_SECONDS = 3
# A server's Retry-After is honored up to this cap, so a bad value can't hang a run.
MAX_RETRY_AFTER_SECONDS = 120


def _retry_after(response: httpx.Response | None) -> float | None:
    """Seconds the server asked us to wait, from a Retry-After header, if any.

    The header holds either seconds or an HTTP date. OpenRouter may send it
    on 429 and 503; when it is missing or unreadable, the fixed delay applies.
    """
    value = response.headers.get("retry-after") if response is not None else None
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            moment = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        seconds = (moment - datetime.now(UTC)).total_seconds()
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_SECONDS)


def _limit_headers(response: httpx.Response | None) -> dict[str, str]:
    """The headers that explain a rate limit, kept for the trace."""
    if response is None:
        return {}
    return {
        name: value
        for name, value in response.headers.items()
        if name.lower() == "retry-after" or name.lower().startswith("x-ratelimit")
    }


def submission_error(arguments: Any) -> str | None:
    """Explain what is wrong with a submitted diagnosis, or None if it is usable.

    Models sometimes submit empty arguments when forced to answer. Rejecting
    those gives the model a chance to repair the answer instead of scoring noise.
    """
    if not isinstance(arguments, dict):
        return "arguments must be a JSON object"
    status = arguments.get("status")
    # A model can nest an object here, and an unhashable value would raise in a
    # set lookup. A wrong type is an invalid answer the model can repair.
    if not isinstance(status, str) or status not in {
        "fault_found",
        "no_fault",
        "unknown",
    }:
        return "status is required and must be fault_found, no_fault or unknown"
    if status == "fault_found":
        category = arguments.get("category")
        if not isinstance(category, str) or category not in CATEGORIES:
            return f"category is required and must be one of {', '.join(CATEGORIES)}"
        if not str(arguments.get("object") or "").strip():
            return "object is required as kind/name"
    return None


class ModelUnavailableError(RuntimeError):
    """The pinned model can't be reached, so no run can be scored.

    Scoring these runs as wrong answers would blame the agent for the
    infrastructure, so the evaluation stops instead.
    """


class ModelAccessError(ModelUnavailableError):
    """The model provider refused the request for an account reason.

    Out of credits, a bad key or a forbidden model. Retrying or moving on to
    the next run can't help, so the evaluation should stop.
    """


class ModelRoutingError(ModelUnavailableError):
    """No endpoint matches the pin: the host stopped serving the model or
    stopped reporting the required precision."""


ACCESS_ERROR_STATUSES = {401, 402, 403}
# OpenRouter answers "No endpoints found" with 404 when routing filters out
# every endpoint, for example after the pinned host changes its precision.
ROUTING_ERROR_STATUSES = {404}


@dataclass(frozen=True)
class AgentRun:
    """What one investigation produced."""

    diagnosis: dict[str, Any] | None
    tool_calls: int
    budget_exhausted: bool
    # True when the diagnosis came from the plain-text fallback, after the
    # model failed to submit usable tool-call arguments.
    text_fallback: bool = False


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
        if not _retryable(response):
            break
        if attempt + 1 < MODEL_ATTEMPTS:
            wait = _retry_after(response)
            time.sleep(
                wait if wait is not None else RETRY_DELAY_SECONDS * (attempt + 1)
            )
    latency = round(time.monotonic() - started, 2)
    if response is not None and response.status_code in ACCESS_ERROR_STATUSES:
        trace({"type": "model_error", "step": step, "status": response.status_code})
        raise ModelAccessError(
            f"the model provider returned HTTP {response.status_code}; "
            "check the account's credits and API key"
        )
    if response is not None and response.status_code in ROUTING_ERROR_STATUSES:
        trace(
            {
                "type": "model_error",
                "step": step,
                "status": response.status_code,
                "body": response.text[:1000],
            }
        )
        raise ModelRoutingError(
            f"no endpoint matches the pinned provider (HTTP {response.status_code}): "
            f"{response.text[:300]}"
        )
    if response is None or _retryable(response):
        status = response.status_code if response is not None else None
        trace(
            {
                "type": "model_error",
                "step": step,
                "status": status,
                "body": response.text[:1000] if response is not None else error,
                # Recorded to learn what OpenRouter actually sends on a limit.
                "headers": _limit_headers(response),
            }
        )
        raise ModelUnavailableError(
            f"the model provider was unavailable after {MODEL_ATTEMPTS} attempts "
            f"({f'HTTP {status}' if status else error})"
        )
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
    # OpenRouter reports a provider failure with HTTP 200 and an error in the
    # body: no choices when every provider failed, or a choice that ended in
    # an error when the provider disconnected mid-answer.
    choice = (payload.get("choices") or [{}])[0]
    if payload.get("error") or choice.get("finish_reason") == "error":
        error_body = payload.get("error") or choice.get("error")
        trace({"type": "model_error", "step": step, "status": 200, "body": error_body})
        raise ModelUnavailableError(
            f"the model provider failed inside a 200 response: {str(error_body)[:300]}"
        )
    message = choice.get("message")
    if not isinstance(message, dict):
        # A 200 with no message is still a provider failure, never the agent's.
        trace({"type": "model_error", "step": step, "status": 200, "body": payload})
        raise ModelUnavailableError(
            f"the model provider sent a 200 response with no message: {str(payload)[:300]}"
        )
    trace(
        {
            "type": "model_message",
            "step": step,
            "content": message.get("content"),
            "tool_calls": message.get("tool_calls"),
            "usage": payload.get("usage"),
            "provider": payload.get("provider"),
            # What served the call. The generation id can be looked up later
            # at OpenRouter's /generation endpoint for the exact endpoint.
            "generation_id": payload.get("id"),
            "served_model": payload.get("model"),
            "service_tier": payload.get("service_tier"),
            "system_fingerprint": payload.get("system_fingerprint"),
            "latency_seconds": latency,
        }
    )
    return message


ENDPOINT_FIELDS = (
    "tag",
    "provider_name",
    "quantization",
    "context_length",
    "max_completion_tokens",
    "pricing",
    "status",
)


def endpoint_snapshot(
    base_url: str,
    model: str,
    provider: str | None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Record what OpenRouter lists for the pinned provider at run start.

    The listing is what the host reports, not a per-request guarantee. A
    failure is recorded instead of raised, so a listing outage can't block
    a run.
    """
    url = f"{base_url}/models/{model}/endpoints"
    try:
        with httpx.Client(timeout=20.0, transport=transport) as http:
            response = http.get(url)
            response.raise_for_status()
            endpoints = response.json()["data"]["endpoints"]
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}
    wanted = (provider or "").lower()
    matches = [
        {field: endpoint.get(field) for field in ENDPOINT_FIELDS}
        for endpoint in endpoints
        if not wanted
        or wanted
        in {
            str(endpoint.get("tag", "")).lower(),
            str(endpoint.get("provider_name", "")).lower(),
        }
    ]
    return {"endpoints": matches}


def _parse_json_object(text: Any) -> Any:
    """Pull the outermost JSON object out of a text reply, or return None."""
    if not isinstance(text, str):
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None


def _request_body(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    submit_only: bool,
    provider: str | None,
    quantization: str | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "tools": [SUBMIT_SCHEMA] if submit_only else tools,
        "temperature": 0,
        # One runaway call once produced about 133,000 tokens.
        "max_tokens": MAX_OUTPUT_TOKENS,
    }
    if seed is not None:
        body["seed"] = seed
    if provider:
        # Pin one upstream endpoint, so routing can't change between calls.
        # require_parameters keeps out a host that would silently ignore one
        # of the parameters above.
        body["provider"] = {
            "order": [provider],
            "allow_fallbacks": False,
            "require_parameters": True,
        }
        if quantization:
            # Fail loudly if the host stops reporting this precision.
            body["provider"]["quantizations"] = [quantization]
    if submit_only:
        # Only the submit tool is offered and one call is required. Naming the
        # function in tool_choice made the model return empty arguments.
        body["tool_choice"] = "required"
    return body


@dataclass
class _State:
    tool_calls_used: int = 0
    submit_only: bool = False
    exhausted: bool = False
    warned: bool = False
    invalid_submissions: int = 0
    nudges: int = 0
    diagnosis: dict[str, Any] | None = None
    done: bool = False

    text_fallback: bool = False

    def result(self) -> AgentRun:
        return AgentRun(
            self.diagnosis, self.tool_calls_used, self.exhausted, self.text_fallback
        )


def _handle_call(
    state: _State,
    call: dict[str, Any],
    call_tool: Callable[[str, dict[str, Any]], str],
    max_tool_calls: int,
) -> tuple[Any, str]:
    """Run one tool call. Returns its parsed arguments and the result text."""
    name = call["function"]["name"]
    try:
        arguments = json.loads(call["function"]["arguments"] or "{}")
    except json.JSONDecodeError:
        arguments = None
    if name == "submit_diagnosis":
        problem = submission_error(arguments)
        if problem is None:
            state.diagnosis = arguments
            state.done = True
            return arguments, "accepted"
        state.invalid_submissions += 1
        state.submit_only = True
        if state.invalid_submissions > MAX_INVALID_SUBMISSIONS:
            state.done = True
        return arguments, f"error: {problem}. Call submit_diagnosis again."
    if arguments is None:
        return arguments, "error: arguments were not valid JSON"
    if state.tool_calls_used >= max_tool_calls:
        return arguments, "error: tool budget used up, call submit_diagnosis"
    state.tool_calls_used += 1
    return arguments, call_tool(name, arguments)


def _budget_message(
    state: _State, max_tool_calls: int, warning_at: int = BUDGET_WARNING_AT
) -> str | None:
    """Tell the model where its budget stands, once near the end and once at it."""
    remaining = max_tool_calls - state.tool_calls_used
    if remaining <= 0 and not state.submit_only:
        state.submit_only = True
        state.exhausted = True
        return FINAL_PROMPT
    if 0 < remaining <= warning_at and not state.warned:
        state.warned = True
        return (
            f"You have {remaining} tool calls left. Use them only if you need them, "
            "then call submit_diagnosis with the conclusion your evidence supports."
        )
    return None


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
    quantization: str | None = None,
    seed: int | None = None,
    transport: httpx.BaseTransport | None = None,
    budget_warning_at: int = BUDGET_WARNING_AT,
) -> AgentRun:
    """Investigate until the model submits a diagnosis or the budget runs out.

    The model is warned when a few tool calls are left, so it can conclude by
    choice. When the budget is used up, only the submit tool is offered. The
    diagnosis is None if the model never submitted a usable one.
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
    state = _State()

    with httpx.Client(timeout=timeout_seconds, transport=transport) as http:
        # Extra turns after the budget is spent, to ask for and repair a submission.
        for step in range(max_tool_calls + 3 + MAX_INVALID_SUBMISSIONS):
            body = _request_body(
                model,
                messages,
                tools,
                state.submit_only,
                provider,
                quantization,
                seed,
            )
            message = _call_model(http, base_url, api_key, body, step, trace)
            if message is None:
                return state.result()
            calls = message.get("tool_calls") or []
            assistant: dict[str, Any] = {
                "role": "assistant",
                "content": message.get("content") or "",
            }
            if calls:
                assistant["tool_calls"] = calls
            messages.append(assistant)

            if not calls:
                state.nudges += 1
                if state.nudges > MAX_NUDGES:
                    break
                state.submit_only = True
                messages.append({"role": "user", "content": FINAL_PROMPT})
                continue

            for call in calls:
                arguments, result = _handle_call(state, call, call_tool, max_tool_calls)
                name = call["function"]["name"]
                if state.diagnosis is not None:
                    trace({"type": "diagnosis", "step": step, "diagnosis": arguments})
                    return state.result()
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
            if state.done:
                break
            note = _budget_message(state, max_tool_calls, budget_warning_at)
            if note:
                trace({"type": "budget_note", "step": step, "content": note})
                messages.append({"role": "user", "content": note})
        # The model never produced usable tool-call arguments. Ask once for
        # the same answer as plain text, which does not go through tool calling.
        body = _request_body(model, messages, [], False, provider, quantization, seed)
        del body["tools"]
        body["messages"] = [
            *messages,
            {"role": "user", "content": TEXT_FALLBACK_PROMPT},
        ]
        message = _call_model(http, base_url, api_key, body, -1, trace)
        answer = _parse_json_object((message or {}).get("content"))
        if submission_error(answer) is None:
            state.diagnosis = answer
            state.text_fallback = True
            trace({"type": "diagnosis", "step": -1, "diagnosis": answer, "via": "text"})
    return state.result()
