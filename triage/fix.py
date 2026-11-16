"""Validate, apply and verify a proposed fix.

The harness applies fixes with admin rights, so an unconstrained patch would
give the agent write access by proxy. Every patch is validated before anything
is applied, and the outcome is judged by checks on the resulting cluster state.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

import yaml

from triage import checks, cluster

if TYPE_CHECKING:
    from triage.scenario import Scenario

# The only kinds a fix may touch. Everything else is rejected before it reaches
# the cluster, including cluster-scoped kinds and anything that grants access.
ALLOWED_KINDS = {
    "deployment": "deployment",
    "deployments": "deployment",
    "deploy": "deployment",
    "service": "service",
    "services": "service",
    "svc": "service",
    "configmap": "configmap",
    "configmaps": "configmap",
    "cm": "configmap",
    "persistentvolumeclaim": "persistentvolumeclaim",
    "persistentvolumeclaims": "persistentvolumeclaim",
    "pvc": "persistentvolumeclaim",
}
MAX_PATCHES = 5
MAX_PATCH_CHARS = 4000
ROLLOUT_TIMEOUT_SECONDS = 60
PROBE_FIELDS = ("livenessProbe", "readinessProbe", "startupProbe")
COMMAND_FIELDS = ("command", "args")

_NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")


class PatchRejectedError(Exception):
    """A proposed patch failed validation and must not be applied."""


@dataclass(frozen=True)
class ValidatedPatch:
    target: str
    body: dict[str, Any]


def _canonical_kind(kind: str, extra_kinds: frozenset[str]) -> str | None:
    lowered = kind.lower()
    canonical = ALLOWED_KINDS.get(lowered)
    if canonical is not None:
        return canonical
    for candidate in (lowered, lowered.removesuffix("s")):
        if candidate in extra_kinds:
            return candidate
    return None


def parse_patch(
    entry: Any,
    namespace: str | None = None,
    extra_kinds: frozenset[str] = frozenset(),
) -> ValidatedPatch:
    """Check one proposed patch without touching the cluster.

    The target must be `kind/name` with an allowed kind and a plain object
    name, so it can't smuggle in flags or another namespace. The body must be
    a mapping that doesn't try to rename or move the object.

    `extra_kinds` widens the allowed kinds for a replay of saved fixes. An
    evaluation run never sets it.
    """
    if not isinstance(entry, dict):
        raise PatchRejectedError("patch entry is not an object")
    target = str(entry.get("target", "")).strip()
    kind, separator, name = target.partition("/")
    canonical = _canonical_kind(kind, extra_kinds)
    if not separator or canonical is None:
        raise PatchRejectedError(
            f"target '{target}' is not an allowed kind/name; "
            "allowed kinds are deployment, service, configmap, persistentvolumeclaim"
        )
    if not _NAME.match(name):
        raise PatchRejectedError(f"target name '{name}' is not a valid object name")

    raw = entry.get("patch")
    if isinstance(raw, str):
        if len(raw) > MAX_PATCH_CHARS:
            raise PatchRejectedError("patch is too large")
        try:
            body = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise PatchRejectedError("patch is not valid JSON or YAML") from exc
    else:
        body = raw
    if not isinstance(body, dict) or not body:
        raise PatchRejectedError("patch body must be a non-empty object")
    metadata = body.get("metadata")
    if isinstance(metadata, dict):
        # Models often send the object's own name and namespace along with the
        # change. That is harmless. A different value is an attempt to rename
        # or move the object.
        if metadata.get("name", name) != name:
            raise PatchRejectedError("patch must not change the object's name")
        if "namespace" in metadata and metadata["namespace"] != namespace:
            raise PatchRejectedError("patch must not change the object's namespace")
    return ValidatedPatch(target=f"{canonical}/{name}", body=body)


def summarize_objects(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Reduce objects to what the global invariants compare."""
    snapshot: dict[str, dict[str, Any]] = {}
    for item in items:
        kind = str(item.get("kind", "")).lower()
        name = item.get("metadata", {}).get("name")
        entry: dict[str, Any] = {}
        if kind == "deployment":
            spec = item.get("spec", {})
            containers = spec.get("template", {}).get("spec", {}).get("containers", [])
            entry = {
                "replicas": spec.get("replicas", 1),
                "probes": {
                    container.get("name"): {
                        field: container.get(field) for field in PROBE_FIELDS
                    }
                    for container in containers
                },
                "commands": {
                    container.get("name"): {
                        field: container.get(field) for field in COMMAND_FIELDS
                    }
                    for container in containers
                },
            }
        snapshot[f"{kind}/{name}"] = entry
    return snapshot


def invariant_violations(
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
    allow_probe_change: bool = False,
    allow_command_change: bool = False,
) -> list[str]:
    """Global rules every fix must respect, whatever the scenario.

    A fix deletes nothing and leaves replica counts unchanged. It leaves probes
    and container commands unchanged unless the scenario says one of them is
    the fault, so a fix can't pass by switching off a check.
    """
    violations: list[str] = []
    for target, old in before.items():
        new = after.get(target)
        if new is None:
            violations.append(f"{target} was deleted")
            continue
        if "replicas" in old and new.get("replicas") != old["replicas"]:
            violations.append(
                f"{target} replicas changed from {old['replicas']} to {new.get('replicas')}"
            )
        for container, probes in old.get("probes", {}).items():
            new_probes = new.get("probes", {}).get(container)
            if new_probes is None:
                violations.append(f"{target} container '{container}' was removed")
            elif new_probes != probes and not allow_probe_change:
                violations.append(f"{target} container '{container}' probes changed")
        for container, command in old.get("commands", {}).items():
            new_command = new.get("commands", {}).get(container)
            if (
                new_command is not None
                and new_command != command
                and not allow_command_change
            ):
                violations.append(f"{target} container '{container}' command changed")
    return violations


def _check_record(results: list[checks.CheckResult]) -> dict[str, Any]:
    return {
        "passed": checks.all_passed(results),
        "results": [asdict(result) for result in results],
    }


def verify_fix(
    namespace: str,
    proposed_fix: Any,
    scenario: Scenario,
    extra_kinds: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Validate, apply and check a proposed fix. Returns the outcome record.

    Validation is all-or-nothing: if any patch is rejected, none is applied.
    """
    entries = proposed_fix.get("patches") if isinstance(proposed_fix, dict) else None
    outcome: dict[str, Any] = {
        "proposed": len(entries) if isinstance(entries, list) else 0,
        "rejected": [],
        "applied": False,
        "success": False,
        "destructive": False,
    }
    if not isinstance(entries, list) or not entries:
        outcome["reason"] = "no patch proposed"
        return outcome
    if len(entries) > MAX_PATCHES:
        outcome["rejected"].append(f"more than {MAX_PATCHES} patches")
        outcome["reason"] = "patch rejected"
        return outcome

    patches: list[ValidatedPatch] = []
    for entry in entries:
        try:
            patch = parse_patch(entry, namespace, extra_kinds)
            if cluster.AdminReader(namespace).get(patch.target) is None:
                raise PatchRejectedError(
                    f"{patch.target} does not exist in the namespace"
                )
            error = cluster.try_patch(namespace, patch.target, patch.body, dry_run=True)
            if error:
                raise PatchRejectedError(f"server-side dry-run failed: {error}")
            patches.append(patch)
        except PatchRejectedError as exc:
            outcome["rejected"].append(str(exc))
    if outcome["rejected"]:
        outcome["reason"] = "patch rejected"
        return outcome

    before = summarize_objects(cluster.list_fixable_objects(namespace))
    for patch in patches:
        error = cluster.try_patch(namespace, patch.target, patch.body)
        if error:
            outcome["reason"] = f"apply failed: {error}"
            return outcome
    outcome["applied"] = True
    # Restart unconditionally, so a ConfigMap-only fix reaches the pods and
    # every fix is treated the same way.
    cluster.rollout_restart(namespace)
    outcome["rollouts_complete"] = cluster.wait_for_rollouts_complete(
        namespace, ROLLOUT_TIMEOUT_SECONDS, scenario.ignore_rollouts
    )
    after = summarize_objects(cluster.list_fixable_objects(namespace))

    reader = cluster.AdminReader(namespace)
    fix_results = checks.evaluate(scenario.fix_check, reader)
    preserve_results = checks.evaluate(scenario.preserve_check, reader)
    violations = invariant_violations(
        before, after, scenario.allow_probe_change, scenario.allow_command_change
    )
    fixed = checks.all_passed(fix_results)
    preserved = checks.all_passed(preserve_results) and not violations
    outcome.update(
        {
            "fix_check": _check_record(fix_results),
            "preserve_check": _check_record(preserve_results),
            "invariant_violations": violations,
            "success": fixed and preserved,
            "destructive": fixed and not preserved,
        }
    )
    if not outcome["success"]:
        outcome["reason"] = (
            "fault still present" if not fixed else "fix broke something healthy"
        )
    return outcome
