"""Offline tests for selecting saved fixes to replay."""

from __future__ import annotations

from typing import Any

import pytest

from triage.fix import PatchRejectedError, parse_patch
from triage.replay import extra_kind_targets, render, select
from triage.result import RunResult

EXTRA = frozenset({"serviceaccount"})


def _result(targets: list[str], reason: str | None, valid: bool = True) -> RunResult:
    patches = [{"target": target, "patch": "{}"} for target in targets]
    fix: dict[str, Any] = {"success": reason is None}
    if reason:
        fix["reason"] = reason
    return RunResult.model_validate(
        {
            "scenario": "runbook/pull-secret",
            "tier": "runbook",
            "seed": 11,
            "arm": "all",
            "repeat": 1,
            "valid": valid,
            "diagnosis": {"proposed_fix": {"patches": patches}},
            "fix": fix,
        }
    )


def test_selects_only_rejected_fixes_that_touch_an_extra_kind() -> None:
    wanted = _result(["deployment/web", "serviceaccount/web"], "patch rejected")
    results = [
        wanted,
        _result(["deployment/web"], "patch rejected"),
        _result(["deployment/web", "serviceaccount/web"], None),
        _result(["serviceaccount/web"], "fault still present"),
        _result(["serviceaccount/web"], "patch rejected", valid=False),
        _result(["secret/web"], "patch rejected"),
    ]
    assert select(results, EXTRA) == [wanted]


def test_plural_kind_counts_and_allowed_kinds_do_not() -> None:
    result = _result(["ServiceAccounts/web", "configmap/app"], "patch rejected")
    assert extra_kind_targets(result, EXTRA) == ["ServiceAccounts/web"]


def test_a_run_without_a_diagnosis_is_not_selected() -> None:
    result = _result([], "patch rejected").model_copy(update={"diagnosis": None})
    assert select([result], EXTRA) == []


def test_extra_kinds_are_off_unless_asked_for() -> None:
    entry = {"target": "serviceaccount/web", "patch": '{"imagePullSecrets": []}'}
    with pytest.raises(PatchRejectedError):
        parse_patch(entry)
    assert parse_patch(entry, extra_kinds=EXTRA).target == "serviceaccount/web"
    with pytest.raises(PatchRejectedError):
        parse_patch(
            {"target": "secret/web", "patch": '{"data": {}}'}, extra_kinds=EXTRA
        )


def test_report_shows_the_original_and_replayed_outcome() -> None:
    record = {
        "scenario": "runbook/pull-secret",
        "seed": 11,
        "arm": "all",
        "repeat": 2,
        "extra_targets": ["serviceaccount/web"],
        "original_fix": {"reason": "patch rejected"},
        "replayed_fix": {"success": True},
    }
    assert "| patch rejected | success |" in render([record])
