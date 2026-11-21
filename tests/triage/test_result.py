"""Offline tests for the result record and the shared kind spellings."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from triage.arms import RULES, SELECTABLE_ARMS, arm_named
from triage.fix import allowed_kind
from triage.kinds import canonical_kind, plural_kind
from triage.result import FixOutcome, RunResult, read_results, write_results

if TYPE_CHECKING:
    from pathlib import Path

IDENTITY: dict[str, object] = {
    "scenario": "plain/x",
    "tier": "plain",
    "seed": 1,
    "arm": "rules",
    "repeat": 1,
}


def test_fields_an_arm_does_not_set_keep_their_defaults() -> None:
    result = RunResult.model_validate(IDENTITY)
    assert result.valid
    assert result.score is None
    assert result.fix is None
    assert result.tool_calls == 0
    assert result.evidence.quotes == 0


def test_a_misspelled_field_is_an_error() -> None:
    with pytest.raises(ValidationError):
        RunResult.model_validate({**IDENTITY, "tool_call": 3})


def test_results_round_trip_through_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    fix = FixOutcome(proposed=1, reason="patch rejected")
    first = RunResult.model_validate({**IDENTITY, "fix": fix})
    second = RunResult.model_validate(
        {**IDENTITY, "seed": 2, "valid": False, "invalid_reason": "x"}
    )
    write_results(path, [first])
    write_results(path, [second], append=True)
    assert read_results(path) == [first, second]


def test_a_record_from_before_newer_fields_still_loads() -> None:
    old = {**IDENTITY, "valid": True, "score": {"status": True, "correct": True}}
    assert RunResult.model_validate(old).docs_searches == 0


@pytest.mark.parametrize(
    ("spelling", "canonical"),
    [
        ("Deployment", "deployment"),
        ("deployments", "deployment"),
        ("deploy", "deployment"),
        ("svc", "service"),
        ("PVC", "persistentvolumeclaim"),
        ("ServiceAccounts", "serviceaccount"),
        ("endpoints", "endpoints"),
        ("widgets", "widget"),
    ],
)
def test_every_spelling_of_a_kind_resolves_to_one(
    spelling: str, canonical: str
) -> None:
    assert canonical_kind(spelling) == canonical


def test_plural_kind_is_what_the_api_uses() -> None:
    assert plural_kind("deploy") == "deployments"
    assert plural_kind("Pod") == "pods"
    assert plural_kind("widget") == "widget"


def test_extra_kinds_widen_the_allowlist_only_when_given() -> None:
    assert allowed_kind("Deployments") == "deployment"
    assert allowed_kind("serviceaccounts") is None
    extra = frozenset({"serviceaccount"})
    assert allowed_kind("serviceaccounts", extra) == "serviceaccount"


def test_arms_are_looked_up_by_saved_name() -> None:
    assert arm_named("rules") is RULES
    assert not RULES.uses_model
    assert all(arm_named(arm.name) is arm for arm in SELECTABLE_ARMS)
    with pytest.raises(ValueError, match="unknown arm"):
        arm_named("everything")


def test_a_record_without_other_findings_loads_as_not_measured() -> None:
    assert RunResult.model_validate(IDENTITY).other_findings is None
