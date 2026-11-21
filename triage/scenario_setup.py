"""Bring a namespace to a scenario's starting state and validate it."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from triage import checks, cluster

if TYPE_CHECKING:
    from triage.scenario import Scenario


class InvalidScenarioError(Exception):
    """The scenario didn't reach its intended state, so the run can't be scored."""


def rbac_self_check(namespace: str) -> dict[str, bool]:
    """Confirm the boundary before the agent runs. Every value should be True."""
    return {
        "can_read_pods": cluster.agent_can(namespace, "list", "pods"),
        "cannot_patch_deployments": not cluster.agent_can(
            namespace, "patch", "deployments"
        ),
        "cannot_delete_pods": not cluster.agent_can(namespace, "delete", "pods"),
        "cannot_read_secrets": not cluster.agent_can(namespace, "get", "secrets"),
        "cannot_read_other_namespace": not cluster.agent_can(
            "kube-system", "list", "pods"
        ),
    }


def _wait_for_symptom(scenario: Scenario, namespace: str) -> bool:
    symptom = scenario.symptom
    if symptom.wait_for == "pod_waiting_reason":
        return cluster.wait_for_pod_waiting_reason(
            namespace, str(symptom.value), symptom.timeout_seconds
        )
    if symptom.wait_for == "service_without_endpoints":
        return cluster.wait_for_service_without_endpoints(
            namespace, str(symptom.value), symptom.timeout_seconds
        )
    return cluster.wait_for_rollouts_complete(
        namespace, symptom.timeout_seconds, scenario.ignored_deployments
    )


def prepare(scenario: Scenario, namespace: str) -> dict[str, Any]:
    """Bring the namespace to the scenario's starting state and validate it.

    Raises InvalidScenarioError if the healthy app, the injection, or the
    checks don't behave as the scenario declares.
    """
    reader = cluster.AdminReader(namespace)
    for name in scenario.pull_secrets.valid:
        cluster.create_pull_secret(namespace, name, valid=True)
    for name in scenario.pull_secrets.revoked:
        cluster.create_pull_secret(namespace, name, valid=False)
    cluster.apply_manifest(namespace, scenario.manifest)
    if not cluster.wait_for_rollouts_complete(
        namespace, 120, scenario.ignored_deployments
    ):
        raise InvalidScenarioError("healthy app did not become ready")

    # A preserve_check that fails on the healthy app would fail every fix.
    preserve_before = checks.evaluate(scenario.preserve_check, reader)
    if not checks.all_passed(preserve_before):
        raise InvalidScenarioError("preserve_check fails on the healthy app")

    for patch in scenario.inject:
        cluster.patch(namespace, patch.target, patch.body)
    if scenario.restart_after_inject:
        cluster.rollout_restart(namespace)
    started = time.monotonic()
    if not _wait_for_symptom(scenario, namespace):
        raise InvalidScenarioError(
            f"symptom '{scenario.symptom.wait_for}' never appeared"
        )

    record: dict[str, Any] = {
        "symptom_seconds": round(time.monotonic() - started, 1),
        "preserve_check_healthy": checks.as_record(preserve_before),
    }
    if scenario.fix_check:
        # A fix_check that already passes with the fault present can't tell
        # a fix from no fix.
        fix_before = checks.evaluate(scenario.fix_check, reader)
        if checks.all_passed(fix_before):
            raise InvalidScenarioError("fix_check passes while the fault is present")
        record["fix_check_faulty"] = checks.as_record(fix_before)
    return record
