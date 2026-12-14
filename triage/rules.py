"""A rule-based diagnosis baseline with no model.

It answers the question "does this need an LLM at all?" for the diagnosis
label. The rules are generic checks of the kind a cluster analyzer runs:
container waiting reasons, restarts, scheduling, storage, endpoints and
rollout state. They are not written against the scenarios, and they propose
no fix.
"""

from __future__ import annotations

from typing import Any

from triage.checks import rollout_complete

IMAGE_PULL_REASONS = {"ImagePullBackOff", "ErrImagePull", "InvalidImageName"}
CRASH_REASONS = {"CrashLoopBackOff", "RunContainerError", "CreateContainerError"}

Objects = dict[str, list[dict[str, Any]]]


def _owner(obj: dict[str, Any], kind: str) -> str | None:
    for reference in obj.get("metadata", {}).get("ownerReferences") or []:
        if reference.get("kind") == kind:
            return str(reference.get("name"))
    return None


def _workload_of(pod: dict[str, Any], objects: Objects) -> str:
    """Name the Deployment behind a pod, or fall back to the pod itself."""
    replica_set_name = _owner(pod, "ReplicaSet")
    for replica_set in objects.get("replicasets", []):
        if replica_set["metadata"]["name"] == replica_set_name:
            deployment = _owner(replica_set, "Deployment")
            if deployment:
                return f"deployment/{deployment}"
    return f"pod/{pod['metadata']['name']}"


def _waiting_reasons(pod: dict[str, Any]) -> set[str]:
    status = pod.get("status", {})
    statuses = (status.get("containerStatuses") or []) + (
        status.get("initContainerStatuses") or []
    )
    return {
        str(item["state"]["waiting"].get("reason"))
        for item in statuses
        if item.get("state", {}).get("waiting")
    }


def _crashing(pod: dict[str, Any]) -> bool:
    """True for a container that keeps exiting with an error.

    Between restarts a crash-looping container is briefly `terminated`, not
    `waiting`, so the waiting reason alone makes the result depend on timing.
    """
    for item in pod.get("status", {}).get("containerStatuses") or []:
        states = (item.get("state", {}), item.get("lastState", {}))
        exited = any(
            state.get("terminated", {}).get("exitCode", 0) != 0 for state in states
        )
        if exited and item.get("restartCount", 0) >= 1:
            return True
    return False


def _unschedulable(pod: dict[str, Any]) -> bool:
    return any(
        condition.get("type") == "PodScheduled"
        and condition.get("status") == "False"
        and condition.get("reason") == "Unschedulable"
        for condition in pod.get("status", {}).get("conditions") or []
    )


def _ready_endpoints(service: str, objects: Objects) -> int:
    return sum(
        1
        for item in objects.get("endpointslices", [])
        if item["metadata"].get("labels", {}).get("kubernetes.io/service-name")
        == service
        for endpoint in item.get("endpoints") or []
        if endpoint.get("conditions", {}).get("ready", True)
    )


def _fault(category: str, target: str, quote: str) -> dict[str, Any]:
    return {
        "status": "fault_found",
        "category": category,
        "object": target,
        "evidence": [{"source": "cluster", "ref": target, "quote": quote}],
    }


def diagnose(objects: Objects) -> dict[str, Any]:
    """Return a diagnosis in the agent's schema, from the first rule that fires.

    Rules run from the most specific signal to the least: a pod that can't
    pull or keeps crashing explains a stuck rollout, so those come first.
    Separate passes keep rule precedence independent of pod order; namespaces
    only hold a handful of pods, so scanning pods multiple times is cheap.

    Precedence:
    1. image_pull (pod waiting on image pull error)
    2. crash_loop (pod waiting on crash error, or terminated with restarts)
    3. scheduling (pod Unschedulable)
    4. storage (PVC Pending)
    5. service_dns (Service with selector and no ready endpoints)
    6. rollout (Deployment rollout incomplete)
    7. no_fault
    """
    pods = objects.get("pods", [])
    for reasons, category in (
        (IMAGE_PULL_REASONS, "image_pull"),
        (CRASH_REASONS, "crash_loop"),
    ):
        for pod in pods:
            hit = _waiting_reasons(pod) & reasons
            if hit:
                return _fault(category, _workload_of(pod, objects), sorted(hit)[0])
    for pod in pods:
        if _crashing(pod):
            return _fault("crash_loop", _workload_of(pod, objects), "restarting")
    for pod in pods:
        if _unschedulable(pod):
            return _fault("scheduling", _workload_of(pod, objects), "Unschedulable")
    for claim in objects.get("persistentvolumeclaims", []):
        if claim.get("status", {}).get("phase") == "Pending":
            return _fault(
                "storage",
                f"persistentvolumeclaim/{claim['metadata']['name']}",
                "Pending",
            )

    for service in objects.get("services", []):
        name = service["metadata"]["name"]
        if service.get("spec", {}).get("selector") and not _ready_endpoints(
            name, objects
        ):
            return _fault("service_dns", f"service/{name}", "no ready endpoints")

    for deployment in objects.get("deployments", []):
        if not rollout_complete(deployment):
            name = deployment["metadata"]["name"]
            return _fault("rollout", f"deployment/{name}", "rollout not complete")
    return {"status": "no_fault", "evidence": []}
