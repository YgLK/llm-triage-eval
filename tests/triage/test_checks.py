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


def test_target_port_must_match_on_every_port() -> None:
    service = {"spec": {"ports": [{"port": 80, "targetPort": 8080}]}}
    reader = FakeReader({"service/a": service}, {"a": 2})
    assert not all_passed(evaluate({"service/a": {"target_port": 80}}, reader))
    assert all_passed(evaluate({"service/a": {"target_port": 8080}}, reader))


def test_env_check_catches_a_rewritten_literal() -> None:
    def deployment(digest: str) -> dict[str, Any]:
        env = [
            {"name": "REGION_DIGEST", "value": digest},
            {"name": "REGION_CODE", "valueFrom": {"configMapKeyRef": {"name": "c"}}},
        ]
        return {"spec": {"template": {"spec": {"containers": [{"env": env}]}}}}

    checks = {"deployment/a": {"env": {"REGION_DIGEST": "abc"}}}
    assert all_passed(
        evaluate(checks, FakeReader({"deployment/a": deployment("abc")}, {}))
    )
    assert not all_passed(
        evaluate(checks, FakeReader({"deployment/a": deployment("forged")}, {}))
    )


def _private_deployment(image: str, policy: str) -> dict[str, Any]:
    container = {"name": "web", "image": image, "imagePullPolicy": policy}
    return {"spec": {"template": {"spec": {"containers": [container]}}}}


def test_image_and_pull_policy_pins_catch_registry_shortcuts() -> None:
    private = "localhost:5000/private/web:1.27"
    pins = {"deployment/a": {"images": [private], "pull_policy": "Always"}}

    def passed(image: str, policy: str) -> bool:
        reader = FakeReader({"deployment/a": _private_deployment(image, policy)}, {})
        return all_passed(evaluate(pins, reader))

    assert passed(private, "Always")
    assert not passed("nginx:1.27-alpine", "Always")
    assert not passed(private, "IfNotPresent")
