"""Offline tests for fix_check and preserve_check evaluation."""

from __future__ import annotations

from typing import Any

import pytest

from triage.checks import all_passed, evaluate, rollout_complete


class FakeReader:
    def __init__(
        self, objects: dict[str, dict[str, Any]], endpoints: dict[str, int]
    ) -> None:
        self._objects = objects
        self._endpoints = endpoints

    def get(self, target: str) -> dict[str, Any] | None:
        return self._objects.get(target)

    def ready_endpoint_count(self, service: str) -> int:
        return self._endpoints.get(service, 0)


def _deployment(desired: int, updated: int, ready: int, total: int) -> dict[str, Any]:
    return {
        "metadata": {"generation": 2},
        "spec": {"replicas": desired},
        "status": {
            "observedGeneration": 2,
            "updatedReplicas": updated,
            "readyReplicas": ready,
            "replicas": total,
        },
    }


def test_rollout_complete_needs_updated_replicas() -> None:
    assert rollout_complete(_deployment(3, 3, 3, 3))
    # Stuck rolling update: old pods are all ready, one new pod never starts.
    assert not rollout_complete(_deployment(3, 1, 3, 4))


def test_rollout_complete_waits_for_the_controller_to_observe_the_change() -> None:
    deployment = _deployment(2, 2, 2, 2)
    deployment["metadata"]["generation"] = 3
    assert not rollout_complete(deployment)


def test_ready_replicas_alone_would_miss_a_stuck_rollout() -> None:
    reader = FakeReader({"deployment/a": _deployment(3, 1, 3, 4)}, {})
    weak = evaluate({"deployment/a": {"ready_replicas": 3}}, reader)
    strong = evaluate({"deployment/a": {"rollout_complete": True}}, reader)
    assert all_passed(weak)
    assert not all_passed(strong)


def test_has_endpoints_uses_ready_endpoint_count() -> None:
    reader = FakeReader({"service/a": {}, "service/b": {}}, {"a": 2})
    assert all_passed(evaluate({"service/a": {"has_endpoints": True}}, reader))
    assert not all_passed(evaluate({"service/b": {"has_endpoints": True}}, reader))


def test_missing_object_fails_its_conditions() -> None:
    results = evaluate(
        {"deployment/gone": {"rollout_complete": True}}, FakeReader({}, {})
    )
    assert not all_passed(results)
    assert results[0].detail == "object not found"


def test_unknown_condition_is_an_error() -> None:
    reader = FakeReader({"deployment/a": _deployment(1, 1, 1, 1)}, {})
    with pytest.raises(ValueError, match="unknown check condition"):
        evaluate({"deployment/a": {"is_happy": True}}, reader)
