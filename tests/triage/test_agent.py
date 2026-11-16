"""Offline tests for the agent loop, with a scripted fake model."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from triage.agent import FINAL_PROMPT, ModelAccessError, run_agent, submission_error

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
