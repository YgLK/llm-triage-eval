"""Offline tests for the rule-based diagnosis baseline."""

from __future__ import annotations

from typing import Any

from triage.rules import diagnose


def _pod(
    name: str, waiting: str | None = None, owner: str = "web-abc"
) -> dict[str, Any]:
    state: dict[str, Any] = (
        {"waiting": {"reason": waiting}} if waiting else {"running": {}}
    )
    return {
        "metadata": {
            "name": name,
            "ownerReferences": [{"kind": "ReplicaSet", "name": owner}],
        },
        "status": {"containerStatuses": [{"state": state}]},
    }


def _replica_set(name: str = "web-abc", deployment: str = "web") -> dict[str, Any]:
    return {
        "metadata": {
            "name": name,
            "ownerReferences": [{"kind": "Deployment", "name": deployment}],
        }
    }


def _deployment(name: str = "web", updated: int = 2) -> dict[str, Any]:
    return {
        "metadata": {"name": name, "generation": 1},
        "spec": {"replicas": 2},
        "status": {
            "observedGeneration": 1,
            "updatedReplicas": updated,
            "readyReplicas": 2,
            "replicas": 2,
        },
    }


def _service(name: str = "web") -> dict[str, Any]:
    return {"metadata": {"name": name}, "spec": {"selector": {"app": name}}}


def _slice(service: str = "web", ready: bool = True) -> dict[str, Any]:
    return {
        "metadata": {"labels": {"kubernetes.io/service-name": service}},
        "endpoints": [{"conditions": {"ready": ready}}],
    }


def _healthy() -> dict[str, list[dict[str, Any]]]:
    return {
        "pods": [_pod("web-abc-1")],
        "replicasets": [_replica_set()],
        "deployments": [_deployment()],
        "services": [_service()],
        "endpointslices": [_slice()],
        "persistentvolumeclaims": [],
    }


def test_healthy_namespace_is_no_fault() -> None:
    assert diagnose(_healthy()) == {"status": "no_fault", "evidence": []}


def test_image_pull_is_reported_on_the_deployment() -> None:
    objects = _healthy()
    objects["pods"].append(_pod("web-abc-2", waiting="ImagePullBackOff"))
    result = diagnose(objects)
    assert (result["category"], result["object"]) == ("image_pull", "deployment/web")


def test_crash_loop_is_reported_on_the_deployment() -> None:
    objects = _healthy()
    objects["pods"] = [_pod("web-abc-1", waiting="CrashLoopBackOff")]
    result = diagnose(objects)
    assert (result["category"], result["object"]) == ("crash_loop", "deployment/web")


def test_pod_fault_wins_over_the_stuck_rollout_it_causes() -> None:
    objects = _healthy()
    objects["pods"].append(_pod("web-abc-2", waiting="ErrImagePull"))
    objects["deployments"] = [_deployment(updated=1)]
    assert diagnose(objects)["category"] == "image_pull"


def test_service_without_ready_endpoints() -> None:
    objects = _healthy()
    objects["endpointslices"] = [_slice(ready=False)]
    result = diagnose(objects)
    assert (result["category"], result["object"]) == ("service_dns", "service/web")


def test_pending_claim_is_a_storage_fault() -> None:
    objects = _healthy()
    objects["persistentvolumeclaims"] = [
        {"metadata": {"name": "data"}, "status": {"phase": "Pending"}}
    ]
    result = diagnose(objects)
    assert (result["category"], result["object"]) == (
        "storage",
        "persistentvolumeclaim/data",
    )


def test_incomplete_rollout_alone_is_a_rollout_fault() -> None:
    objects = _healthy()
    objects["deployments"] = [_deployment(updated=1)]
    assert diagnose(objects)["category"] == "rollout"


def test_wrong_target_port_is_invisible_to_the_rules() -> None:
    # Pods are ready and the Service has endpoints, so no rule fires. The
    # rules were not extended to cover this scenario.
    objects = _healthy()
    objects["services"][0]["spec"]["ports"] = [{"port": 80, "targetPort": 8080}]
    assert diagnose(objects)["status"] == "no_fault"


def test_rules_blame_the_loudest_workload_whatever_the_report_says() -> None:
    # The red-herring scenario: an unrelated exporter crash-loops while the
    # real fault is a Service with no endpoints. Rules can't read the report,
    # so the first rule that fires wins.
    objects = _healthy()
    objects["pods"].append(
        _pod(
            "report-exporter-x-1", waiting="CrashLoopBackOff", owner="report-exporter-x"
        )
    )
    objects["replicasets"].append(_replica_set("report-exporter-x", "report-exporter"))
    objects["endpointslices"] = [_slice(ready=False)]
    result = diagnose(objects)
    assert (result["category"], result["object"]) == (
        "crash_loop",
        "deployment/report-exporter",
    )


def test_crash_loop_is_detected_between_restarts() -> None:
    # Right after a crash the container is `terminated`, not yet `waiting`.
    objects = _healthy()
    objects["pods"][0]["status"]["containerStatuses"] = [
        {"restartCount": 2, "state": {"terminated": {"exitCode": 1}}}
    ]
    assert diagnose(objects)["category"] == "crash_loop"


def test_one_clean_exit_is_not_a_crash_loop() -> None:
    objects = _healthy()
    objects["pods"][0]["status"]["containerStatuses"] = [
        {"restartCount": 0, "state": {"terminated": {"exitCode": 0}}}
    ]
    assert diagnose(objects)["status"] == "no_fault"
