"""Offline tests for the agent loop, with a scripted fake model."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from triage.agent import (
    FINAL_PROMPT,
    ModelAccessError,
    ModelRoutingError,
    ModelUnavailableError,
    endpoint_snapshot,
    run_agent,
    submission_error,
)

if TYPE_CHECKING:
    from collections.abc import Callable

VALID = {"status": "no_fault", "evidence": []}


def _call(name: str, arguments: dict[str, Any], call_id: str = "c1") -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class FakeModel:
    """Replies with scripted tool calls and records every request body."""

    def __init__(self, turns: list[list[dict[str, Any]] | str]) -> None:
        self._turns = turns
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        turn = self._turns[min(len(self.requests) - 1, len(self._turns) - 1)]
        if isinstance(turn, str):
            message: dict[str, Any] = {"role": "assistant", "content": turn}
        else:
            message = {"role": "assistant", "content": "", "tool_calls": turn}
        return httpx.Response(200, json={"choices": [{"message": message}]})


def _run(
    model: FakeModel, max_tool_calls: int = 5, budget_warning_at: int = 0
) -> tuple[Any, list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    run = run_agent(
        report="something is wrong",
        namespace="sc-test",
        tool_schemas=[],
        call_tool=lambda _name, _arguments: "ok",
        model="fake",
        api_key="unused",
        base_url="http://model.test",
        trace=records.append,
        max_tool_calls=max_tool_calls,
        transport=httpx.MockTransport(model),
        budget_warning_at=budget_warning_at,
    )
    return run, records


def _user_messages(request: dict[str, Any]) -> list[str]:
    return [m["content"] for m in request["messages"] if m["role"] == "user"]


def test_submission_ends_the_run() -> None:
    model = FakeModel([[_call("get_events", {})], [_call("submit_diagnosis", VALID)]])
    run, _ = _run(model)
    assert run.diagnosis == VALID
    assert run.tool_calls == 1
    assert not run.budget_exhausted


def test_model_is_warned_before_the_budget_runs_out() -> None:
    model = FakeModel(
        [
            [_call("get_events", {})],
            [_call("get_events", {})],
            [_call("submit_diagnosis", VALID)],
        ]
    )
    run, _ = _run(model, max_tool_calls=5, budget_warning_at=3)
    # After the second call three are left, which triggers the warning once.
    assert "You have 3 tool calls left" in _user_messages(model.requests[2])[-1]
    assert not run.budget_exhausted
    assert "tool_choice" not in model.requests[2]


def test_exhausted_budget_offers_only_the_submit_tool() -> None:
    investigate = [_call("get_events", {}, "a"), _call("get_events", {}, "b")]
    model = FakeModel([investigate, [_call("submit_diagnosis", VALID)]])
    run, _ = _run(model, max_tool_calls=2)
    final = model.requests[1]
    assert run.budget_exhausted
    assert run.diagnosis == VALID
    assert _user_messages(final)[-1] == FINAL_PROMPT
    assert [tool["function"]["name"] for tool in final["tools"]] == ["submit_diagnosis"]
    assert final["tool_choice"] == "required"


def test_empty_submission_can_be_repaired() -> None:
    model = FakeModel(
        [[_call("submit_diagnosis", {})], [_call("submit_diagnosis", VALID)]]
    )
    run, records = _run(model)
    assert run.diagnosis == VALID
    errors = [r["result"] for r in records if r["type"] == "tool_result"]
    assert "status is required" in errors[0]


def test_repeated_empty_submissions_fall_back_to_plain_text() -> None:
    empty = [_call("submit_diagnosis", {})]
    reply = 'Here it is:\n```json\n{"status": "no_fault", "evidence": []}\n```'
    model = FakeModel([empty, empty, empty, reply])
    run, _ = _run(model)
    assert run.diagnosis == VALID
    assert run.text_fallback
    # The fallback request offers no tools, so it can't come back empty again.
    assert "tools" not in model.requests[3]
    assert "tool_choice" not in model.requests[3]


def test_no_diagnosis_when_the_fallback_also_fails() -> None:
    model = FakeModel([[_call("submit_diagnosis", {})]])
    run, _ = _run(model)
    assert run.diagnosis is None
    assert not run.text_fallback
    assert len(model.requests) == 4


def test_tool_calls_past_the_budget_are_refused() -> None:
    calls = [_call("get_events", {}, str(index)) for index in range(4)]
    model = FakeModel([calls, [_call("submit_diagnosis", VALID)]])
    run, records = _run(model, max_tool_calls=2)
    results = [r["result"] for r in records if r["type"] == "tool_result"]
    assert (
        results
        == ["ok", "ok"] + ["error: tool budget used up, call submit_diagnosis"] * 2
    )
    assert run.tool_calls == 2


def test_every_request_caps_output_tokens() -> None:
    model = FakeModel([[_call("submit_diagnosis", VALID)]])
    _run(model)
    assert model.requests[0]["max_tokens"] == 4000


def test_budget_warning_is_off_by_default() -> None:
    model = FakeModel(
        [
            [_call("get_events", {})],
            [_call("get_events", {})],
            [_call("submit_diagnosis", VALID)],
        ]
    )
    _, records = _run(model, max_tool_calls=5)
    assert not [record for record in records if record["type"] == "budget_note"]


def test_out_of_credits_stops_the_run_instead_of_scoring_a_failure() -> None:
    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": {"message": "more credits needed"}})

    with pytest.raises(ModelAccessError, match="HTTP 402"):
        run_agent(
            report="something is wrong",
            namespace="sc-test",
            tool_schemas=[],
            call_tool=lambda _name, _arguments: "ok",
            model="fake",
            api_key="unused",
            base_url="http://model.test",
            trace=lambda _record: None,
            transport=httpx.MockTransport(refuse),
        )


def test_a_nested_object_in_a_field_is_an_invalid_submission_not_a_crash() -> None:
    # Seen in the M7 run: the model put the whole answer inside `status`.
    nested = {"status": {"status": "fault_found", "category": "image_pull"}}
    assert submission_error(nested) is not None
    assert submission_error(
        {"status": "fault_found", "category": {"x": 1}, "object": "a/b"}
    )
    assert (
        submission_error({"status": "fault_found", "category": ["image_pull"]})
        is not None
    )


def _pinned_run(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    requests: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return handler(request)

    run_agent(
        report="something is wrong",
        namespace="sc-test",
        tool_schemas=[],
        call_tool=lambda _name, _arguments: "ok",
        model="fake",
        api_key="unused",
        base_url="http://model.test",
        trace=records.append,
        transport=httpx.MockTransport(record),
        **kwargs,
    )
    return requests, records


def test_pinned_provider_disables_fallbacks_and_requires_parameters() -> None:
    requests, _ = _pinned_run(
        FakeModel([[_call("submit_diagnosis", VALID)]]),
        provider="deepinfra/fp8",
        quantization="fp8",
    )
    assert requests[0]["provider"] == {
        "order": ["deepinfra/fp8"],
        "allow_fallbacks": False,
        "require_parameters": True,
        "quantizations": ["fp8"],
    }
    assert "seed" not in requests[0]


def test_no_quantization_filter_or_seed_unless_asked() -> None:
    requests, _ = _pinned_run(
        FakeModel([[_call("submit_diagnosis", VALID)]]), provider="DeepInfra"
    )
    assert "quantizations" not in requests[0]["provider"]
    seeded, _ = _pinned_run(FakeModel([[_call("submit_diagnosis", VALID)]]), seed=7)
    assert seeded[0]["seed"] == 7
    assert "provider" not in seeded[0]


def test_trace_records_what_served_each_call() -> None:
    def served(_request: httpx.Request) -> httpx.Response:
        message = {
            "role": "assistant",
            "content": "",
            "tool_calls": [_call("submit_diagnosis", VALID)],
        }
        return httpx.Response(
            200,
            json={
                "id": "gen-123",
                "model": "fake-20261017",
                "provider": "DeepInfra",
                "service_tier": "default",
                "system_fingerprint": "fp-1",
                "choices": [{"message": message}],
            },
        )

    _, records = _pinned_run(served)
    message = next(r for r in records if r["type"] == "model_message")
    assert message["generation_id"] == "gen-123"
    assert message["served_model"] == "fake-20261017"
    assert message["service_tier"] == "default"
    assert message["system_fingerprint"] == "fp-1"


LISTING = {
    "data": {
        "endpoints": [
            {
                "tag": "deepinfra/fp8",
                "provider_name": "DeepInfra",
                "quantization": "fp8",
            },
            {
                "tag": "deepinfra/fp8/flex",
                "provider_name": "DeepInfra",
                "quantization": "fp8",
            },
            {"tag": "wafer", "provider_name": "Wafer", "quantization": "mxfp4"},
        ]
    }
}


def test_endpoint_snapshot_keeps_only_the_pinned_endpoint() -> None:
    seen: list[str] = []

    def listing(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=LISTING)

    transport = httpx.MockTransport(listing)
    by_tag = endpoint_snapshot("http://model.test", "m/x", "deepinfra/fp8", transport)
    assert seen == ["http://model.test/models/m/x/endpoints"]
    assert [e["tag"] for e in by_tag["endpoints"]] == ["deepinfra/fp8"]
    assert by_tag["endpoints"][0]["quantization"] == "fp8"
    by_name = endpoint_snapshot("http://model.test", "m/x", "DeepInfra", transport)
    assert [e["tag"] for e in by_name["endpoints"]] == [
        "deepinfra/fp8",
        "deepinfra/fp8/flex",
    ]


def test_endpoint_snapshot_records_a_failure_instead_of_raising() -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(503))
    snapshot = endpoint_snapshot("http://model.test", "m/x", "deepinfra/fp8", transport)
    assert set(snapshot) == {"error"}
    assert "503" in snapshot["error"]


def _failing_run(
    handler: Callable[[httpx.Request], httpx.Response],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    run_agent(
        report="something is wrong",
        namespace="sc-test",
        tool_schemas=[],
        call_tool=lambda _name, _arguments: "ok",
        model="fake",
        api_key="unused",
        base_url="http://model.test",
        trace=records.append,
        transport=httpx.MockTransport(handler),
    )
    return records


def test_no_matching_endpoint_stops_the_run_instead_of_scoring_a_failure() -> None:
    body = {
        "error": {
            "message": "No endpoints found for the request with quantization: fp8."
        }
    }
    with pytest.raises(ModelRoutingError, match="No endpoints found"):
        _failing_run(lambda _request: httpx.Response(404, json=body))


def test_provider_down_after_retries_stops_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("triage.agent.RETRY_DELAY_SECONDS", 0)
    calls: list[int] = []

    def down(_request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(503)

    with pytest.raises(ModelUnavailableError, match="HTTP 503"):
        _failing_run(down)
    assert len(calls) == 3


def test_unreachable_provider_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("triage.agent.RETRY_DELAY_SECONDS", 0)

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ModelUnavailableError, match="ConnectError"):
        _failing_run(unreachable)


@pytest.mark.parametrize("status", [501, 520, 524])
def test_any_5xx_is_retried_and_then_stops_the_run(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    # Cloudflare's 520 to 524 can come from OpenRouter's edge. They are an
    # outage, not a bad request, so they must not be scored as a failed run.
    monkeypatch.setattr("triage.agent.RETRY_DELAY_SECONDS", 0)
    calls: list[int] = []

    def down(_request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(status)

    with pytest.raises(ModelUnavailableError, match=f"HTTP {status}"):
        _failing_run(down)
    assert len(calls) == 3


def test_routing_and_access_errors_share_the_abort_path() -> None:
    assert issubclass(ModelRoutingError, ModelUnavailableError)
    assert issubclass(ModelAccessError, ModelUnavailableError)


def test_a_rejected_request_is_still_a_failed_run_not_an_abort() -> None:
    records = _failing_run(lambda _request: httpx.Response(400, text="bad request"))
    assert records[-1]["type"] == "model_error"
    assert records[-1]["status"] == 400


def test_a_provider_error_inside_a_200_stops_the_run() -> None:
    every_provider_failed = {
        "id": "gen-1",
        "error": {"code": 502, "message": "Provider returned error"},
    }
    with pytest.raises(ModelUnavailableError, match="Provider returned error"):
        _failing_run(lambda _request: httpx.Response(200, json=every_provider_failed))


@pytest.mark.parametrize(
    "payload",
    [{"id": "gen-1", "choices": []}, {"id": "gen-1"}, {"choices": [{}]}],
)
def test_a_200_without_a_message_stops_the_run(payload: dict[str, Any]) -> None:
    with pytest.raises(ModelUnavailableError, match="no message"):
        _failing_run(lambda _request: httpx.Response(200, json=payload))


def test_a_choice_that_ended_in_an_error_stops_the_run() -> None:
    disconnected = {
        "choices": [
            {
                "message": {"role": "assistant", "content": "partial"},
                "finish_reason": "error",
                "error": {"code": 502, "message": "Provider disconnected mid-stream"},
            }
        ]
    }
    with pytest.raises(ModelUnavailableError, match="disconnected"):
        _failing_run(lambda _request: httpx.Response(200, json=disconnected))


def test_retry_waits_as_long_as_retry_after_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []
    monkeypatch.setattr("triage.agent.time.sleep", waits.append)
    replies = iter(
        [
            httpx.Response(429, headers={"Retry-After": "17"}),
            httpx.Response(503),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [_call("submit_diagnosis", VALID)],
                            }
                        }
                    ]
                },
            ),
        ]
    )
    _failing_run(lambda _request: next(replies))
    # The header sets the first wait; without one, the fixed second delay applies.
    assert waits == [17.0, 6]


def test_retry_after_is_capped_and_bad_values_fall_back() -> None:
    from triage.agent import MAX_RETRY_AFTER_SECONDS, _retry_after

    assert _retry_after(httpx.Response(429, headers={"Retry-After": "9999"})) == (
        MAX_RETRY_AFTER_SECONDS
    )
    assert _retry_after(httpx.Response(429, headers={"Retry-After": "soon"})) is None
    assert _retry_after(httpx.Response(429)) is None
    past = "Fri, 01 Jan 2021 00:00:00 GMT"
    assert _retry_after(httpx.Response(503, headers={"Retry-After": past})) == 0.0


def test_rate_limit_headers_are_traced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("triage.agent.time.sleep", lambda _seconds: None)
    limited = httpx.Response(
        429,
        headers={"Retry-After": "1", "X-RateLimit-Remaining": "0", "Server": "x"},
    )
    records: list[dict[str, Any]] = []
    with pytest.raises(ModelUnavailableError):
        run_agent(
            report="r",
            namespace="sc-test",
            tool_schemas=[],
            call_tool=lambda _name, _arguments: "ok",
            model="fake",
            api_key="unused",
            base_url="http://model.test",
            trace=records.append,
            transport=httpx.MockTransport(lambda _request: limited),
        )
    headers = {k.lower(): v for k, v in records[-1]["headers"].items()}
    assert headers == {"retry-after": "1", "x-ratelimit-remaining": "0"}


@pytest.mark.parametrize("evidence", [5, True, "a quote", {"quote": "x"}])
def test_evidence_that_is_not_a_list_is_an_invalid_submission(evidence: Any) -> None:
    # Scoring iterates the evidence. Accepting these raised there, and the run
    # was dropped as invalid instead of scored.
    assert submission_error({"status": "no_fault", "evidence": evidence})
    assert submission_error({"status": "no_fault", "evidence": None}) is None


@pytest.mark.parametrize("arguments", ["[]", '"pods"', "5", "null"])
def test_tool_arguments_that_are_not_an_object_never_reach_the_tool(
    arguments: str,
) -> None:
    reached: list[Any] = []
    call = {"id": "c1", "function": {"name": "get_events", "arguments": arguments}}
    model = FakeModel([[call], [_call("submit_diagnosis", VALID)]])
    run = run_agent(
        report="something is wrong",
        namespace="sc-test",
        tool_schemas=[],
        call_tool=lambda _name, received: reached.append(received) or "ok",
        model="fake",
        api_key="unused",
        base_url="http://model.test",
        trace=lambda _record: None,
        transport=httpx.MockTransport(model),
    )
    assert reached == []
    assert run.tool_calls == 0
    assert run.diagnosis == VALID


@pytest.mark.parametrize(
    "value", ["nan", "Wed, 21 Oct 2026 07:28:00", "Wed, 21 Oct 2026 07:28:00 -0000"]
)
def test_retry_after_never_returns_a_wait_that_sleep_rejects(value: str) -> None:
    from triage.agent import MAX_RETRY_AFTER_SECONDS, _retry_after

    wait = _retry_after(httpx.Response(429, headers={"Retry-After": value}))
    assert wait is None or 0 <= wait <= MAX_RETRY_AFTER_SECONDS
