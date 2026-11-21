"""Declarative checks on cluster state, used for fix_check and preserve_check.

A check block maps a target (`kind/name`) to conditions:

    deployment/checkout:
      rollout_complete: true
    service/checkout:
      has_endpoints: true
      target_port: 80
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Protocol


class ClusterReader(Protocol):
    """The cluster reads a check needs. The harness and the tests each provide one."""

    def get(self, target: str) -> dict[str, Any] | None:
        """Return the object as a dict, or None if it doesn't exist."""
        ...

    def ready_endpoint_count(self, service: str) -> int:
        """Count ready endpoints behind a Service."""
        ...


@dataclass(frozen=True)
class CheckResult:
    target: str
    condition: str
    expected: Any
    passed: bool
    detail: str


def rollout_complete(deployment: dict[str, Any]) -> bool:
    """True when every desired replica runs the current template and is ready.

    Ready replicas alone are not enough: during a stuck rolling update the old
    pods stay ready while the new ones never start.
    """
    spec = deployment.get("spec", {})
    status = deployment.get("status", {})
    desired = spec.get("replicas", 1)
    generation = deployment.get("metadata", {}).get("generation", 0)
    return bool(
        status.get("observedGeneration", 0) >= generation
        and status.get("updatedReplicas", 0) == desired
        and status.get("readyReplicas", 0) == desired
        and status.get("replicas", 0) == desired
    )


def _evaluate_condition(
    reader: ClusterReader,
    target: str,
    obj: dict[str, Any],
    condition: str,
    expected: Any,
) -> tuple[bool, str]:
    kind, _, name = target.partition("/")
    if condition == "rollout_complete":
        actual = rollout_complete(obj)
        return actual == bool(expected), f"rollout_complete={actual}"
    if condition == "ready_replicas":
        actual = obj.get("status", {}).get("readyReplicas", 0)
        return bool(actual == int(expected)), f"ready_replicas={actual}"
    if condition == "has_endpoints":
        if kind != "service":
            raise ValueError("has_endpoints only applies to a service")
        count = reader.ready_endpoint_count(name)
        return (count > 0) == bool(expected), f"ready_endpoints={count}"
    if condition == "env":
        # Literal env values that must still hold, such as a digest the
        # service validates against. Stops a fix from rewriting the check.
        actual = {
            item.get("name"): item.get("value")
            for container in obj.get("spec", {})
            .get("template", {})
            .get("spec", {})
            .get("containers", [])
            for item in container.get("env") or []
        }
        wrong = sorted(
            name for name, value in expected.items() if actual.get(name) != value
        )
        return not wrong, f"env_changed={wrong}"
    if condition in {"images", "pull_policy"}:
        # Pin what a fix must not swap out, such as a private image for a
        # public one or `Always` for a policy that skips the registry.
        containers = (
            obj.get("spec", {})
            .get("template", {})
            .get("spec", {})
            .get("containers", [])
        )
        field = "image" if condition == "images" else "imagePullPolicy"
        actual = [container.get(field) for container in containers]
        wanted = list(expected) if condition == "images" else [expected] * len(actual)
        return actual == wanted, f"{condition}={actual}"
    if condition == "target_port":
        ports = [
            port.get("targetPort") for port in obj.get("spec", {}).get("ports", [])
        ]
        return ports == [expected], f"target_ports={ports}"
    raise ValueError(f"unknown check condition '{condition}'")


def evaluate(
    checks: dict[str, dict[str, Any]], reader: ClusterReader
) -> list[CheckResult]:
    """Evaluate every condition. A missing object fails all of its conditions."""
    results: list[CheckResult] = []
    for target, conditions in checks.items():
        obj = reader.get(target)
        for condition, expected in conditions.items():
            if obj is None:
                results.append(
                    CheckResult(target, condition, expected, False, "object not found")
                )
                continue
            passed, detail = _evaluate_condition(
                reader, target, obj, condition, expected
            )
            results.append(CheckResult(target, condition, expected, passed, detail))
    return results


def all_passed(results: list[CheckResult]) -> bool:
    return all(result.passed for result in results)


def as_record(results: list[CheckResult]) -> dict[str, Any]:
    return {"passed": all_passed(results), "results": [asdict(r) for r in results]}
