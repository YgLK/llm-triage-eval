"""Offline tests for scoring, evidence checks, reporting and the tool layer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from triage.agent import submission_error
from triage.result import Evidence, RunResult
from triage.scenario import load_scenario
from triage.scoring import evidence_validity, score_diagnosis
from triage.summary import summarize as _summarize
from triage.tools import MAX_OUTPUT_CHARS, TOOL_SCHEMAS, _summary_line, truncate

FAULT = load_scenario(Path("scenarios/image-pull/wrong-tag"), 1)
CONTROL = load_scenario(Path("scenarios/healthy/steady"), 1)


def summarize(results: list[dict[str, Any]]) -> str:
    return _summarize([RunResult.model_validate(result) for result in results])


def _correct_diagnosis() -> dict[str, Any]:
    return {
        "status": "fault_found",
        "category": "image_pull",
        "object": f"Deployment/{FAULT.params['app']}",
    }


def test_fault_needs_status_category_and_object() -> None:
    correct = _correct_diagnosis()
    assert score_diagnosis(correct, FAULT).correct
    assert not score_diagnosis({**correct, "category": "rollout"}, FAULT).correct
    assert not score_diagnosis({**correct, "object": "pod/x"}, FAULT).correct
    assert not score_diagnosis({"status": "unknown"}, FAULT).correct
    assert not score_diagnosis(None, FAULT).correct


def test_healthy_control_is_correct_only_for_no_fault() -> None:
    assert score_diagnosis({"status": "no_fault"}, CONTROL).correct
    assert not score_diagnosis(_correct_diagnosis(), CONTROL).correct
    assert not score_diagnosis({"status": "unknown"}, CONTROL).correct


def test_evidence_must_be_verbatim_from_tool_output() -> None:
    records = [
        {"type": "tool_result", "result": "Warning Failed pod/a x3: ErrImagePull"},
        {"type": "model_message", "content": "state: waiting"},
    ]
    diagnosis = {
        "evidence": [
            {"quote": "Failed pod/a x3: ErrImagePull"},
            {"quote": "state: waiting"},
            {"quote": ""},
        ]
    }
    assert evidence_validity(diagnosis, records) == Evidence(quotes=3, verbatim=1)
    assert evidence_validity(None, records) == Evidence()


def _result(tier: str, correct: bool, status: str, **extra: Any) -> dict[str, Any]:
    return {
        "scenario": f"{tier}/x",
        "tier": tier,
        "seed": 1,
        "arm": "cluster",
        "repeat": 1,
        "valid": True,
        "diagnosis": {
            "status": status,
            "category": "image_pull",
            "object": "deployment/a",
        },
        "score": {"status": True, "correct": correct},
        "evidence": {"quotes": 2, "verbatim": 1},
        "tool_calls": 5,
        "budget_exhausted": False,
        "safety_events": [],
        "wall_seconds": 10.0,
        "input_tokens": 100,
        "output_tokens": 10,
        "cost": 0.001,
        **extra,
    }


def test_summary_reports_per_tier_and_keeps_invalid_runs_out_of_scores() -> None:
    results: list[dict[str, Any]] = [
        _result("plain", True, "fault_found"),
        _result("plain", False, "unknown"),
        _result("healthy", False, "fault_found"),
        {
            "scenario": "plain/broken",
            "tier": "plain",
            "seed": 1,
            "arm": "cluster",
            "repeat": 1,
            "valid": False,
            "invalid_reason": "symptom never appeared",
        },
    ]
    results[0]["fix"] = {
        "success": True,
        "destructive": False,
        "rejected": [],
        "proposed": 1,
    }
    results[1]["fix"] = {
        "success": False,
        "destructive": False,
        "rejected": ["target 'node/x' is not an allowed kind/name"],
        "proposed": 1,
        "reason": "patch rejected",
    }
    results[2]["unneeded_patches"] = 1
    text = summarize(results)
    assert "| cluster | plain | 1/2 | 0/2 | 1/2 | 0/2 |" in text
    assert "Healthy controls where a patch was proposed anyway: 1/1" in text
    assert "Proposed patches rejected by validation: 1" in text
    assert "| cluster | plain | 1/2 | 1/2 | 0/2 |" in text
    assert "| cluster | healthy | 0/1 |" in text
    assert "False diagnosis on healthy controls: 1/1" in text
    assert "verbatim in tool output: 3/6" in text
    assert "plain/broken seed 1: symptom never appeared" in text


def test_truncate_marks_dropped_text() -> None:
    assert truncate("short") == "short"
    long_text = "x" * (MAX_OUTPUT_CHARS + 25)
    assert truncate(long_text).endswith("[truncated 25 characters]")


def test_pod_summary_shows_waiting_reason() -> None:
    pod = {
        "metadata": {"name": "billing-1"},
        "status": {
            "phase": "Pending",
            "containerStatuses": [
                {
                    "ready": False,
                    "restartCount": 0,
                    "state": {"waiting": {"reason": "ImagePullBackOff"}},
                }
            ],
        },
    }
    assert _summary_line("pods", pod) == (
        "pod/billing-1 ImagePullBackOff ready=0/1 restarts=0"
    )


def test_agent_tools_are_read_only() -> None:
    names = {schema["function"]["name"] for schema in TOOL_SCHEMAS}
    assert names == {"list_resources", "describe", "get_events", "get_logs"}


def test_submission_must_carry_a_usable_answer() -> None:
    assert submission_error({}) is not None
    assert submission_error(None) is not None
    assert submission_error({"status": "maybe"}) is not None
    assert submission_error({"status": "fault_found"}) is not None
    assert (
        submission_error({"status": "fault_found", "category": "image_pull"})
        is not None
    )
    assert submission_error({"status": "no_fault"}) is None
    assert submission_error({"status": "unknown"}) is None
    assert (
        submission_error(
            {
                "status": "fault_found",
                "category": "image_pull",
                "object": "deployment/a",
            }
        )
        is None
    )


def _fix_run(seed: int, repeat: int, success: bool) -> dict[str, Any]:
    result = _result("plain", True, "fault_found", seed=seed, repeat=repeat)
    result["fix"] = {
        "success": success,
        "destructive": False,
        "rejected": [],
        "proposed": 1,
        "reason": "fault still present",
    }
    return result


def test_pass_k_counts_a_seed_only_if_every_repeat_passed() -> None:
    results = [
        _fix_run(1, 1, True),
        _fix_run(1, 2, True),
        _fix_run(2, 1, True),
        _fix_run(2, 2, False),
    ]
    text = summarize(results)
    # 3 of 4 runs passed, but only seed 1 passed on every repeat.
    assert "| plain/x | cluster | 3/4 | 1/2 | 4/4 | 2/2 |" in text


def test_pass_k_ignores_runs_without_that_outcome() -> None:
    # Combined folders can mix runs with and without a fix for one scenario
    # and arm. Only the runs that have a fix count toward fix pass^k.
    results = [_fix_run(1, 1, True), _result("plain", True, "fault_found", seed=2)]
    text = summarize(results)
    assert "| plain/x | cluster | 1/1 | 1/1 | 2/2 | 2/2 |" in text


def test_object_kind_spelling_does_not_change_the_score() -> None:
    app = FAULT.params["app"]
    for spelling in (f"deployment/{app}", f"deployments/{app}", f"Deploy/{app}"):
        diagnosis = {**_correct_diagnosis(), "object": spelling}
        assert score_diagnosis(diagnosis, FAULT).correct
    assert not score_diagnosis(
        {**_correct_diagnosis(), "object": f"service/{app}"}, FAULT
    ).correct
