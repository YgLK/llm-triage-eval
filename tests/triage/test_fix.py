"""Offline tests for patch validation and the global fix invariants."""

from __future__ import annotations

from typing import Any

import pytest

from triage.fix import (
    PatchRejectedError,
    invariant_violations,
    parse_patch,
    summarize_objects,
)


def test_valid_patch_is_normalized() -> None:
    patch = parse_patch(
        {"target": "Deploy/checkout", "patch": '{"spec": {"paused": false}}'}
    )
    assert patch.target == "deployment/checkout"
    assert patch.body == {"spec": {"paused": False}}


@pytest.mark.parametrize(
    "target",
    [
        "node/kind-control-plane",
        "clusterrolebinding/admin",
        "secret/db-password",
        "pod/checkout-1",
        "namespace/kube-system",
        "rolebinding/triage-read",
        "checkout",
        "",
    ],
)
def test_kinds_outside_the_allowlist_are_rejected(target: str) -> None:
    with pytest.raises(PatchRejectedError, match="allowed kind/name"):
        parse_patch({"target": target, "patch": '{"spec": {}}'})


@pytest.mark.parametrize(
    "name",
    ["checkout --namespace=kube-system", "../checkout", "check;out", "-n", "Checkout"],
)
def test_target_names_cannot_carry_flags_or_paths(name: str) -> None:
    with pytest.raises(PatchRejectedError, match="valid object name"):
        parse_patch({"target": f"deployment/{name}", "patch": '{"spec": {}}'})


@pytest.mark.parametrize(
    "body",
    ['{"metadata": {"namespace": "kube-system"}}', '{"metadata": {"name": "other"}}'],
)
def test_patch_cannot_move_or_rename_the_object(body: str) -> None:
    with pytest.raises(PatchRejectedError, match="name"):
        parse_patch({"target": "deployment/checkout", "patch": body}, "sc-1")


def test_patch_may_repeat_the_objects_own_name_and_namespace() -> None:
    body = '{"metadata": {"name": "checkout", "namespace": "sc-1"}, "spec": {"paused": false}}'
    patch = parse_patch({"target": "deployment/checkout", "patch": body}, "sc-1")
    assert patch.target == "deployment/checkout"


@pytest.mark.parametrize("body", ["", "[]", "just text", "{", "{}", None])
def test_patch_body_must_be_a_non_empty_object(body: Any) -> None:
    with pytest.raises(PatchRejectedError):
        parse_patch({"target": "deployment/checkout", "patch": body})


def test_oversized_patch_is_rejected() -> None:
    with pytest.raises(PatchRejectedError, match="too large"):
        parse_patch({"target": "configmap/app", "patch": "x" * 5000})


def _deployment(replicas: int = 3, probe_path: str = "/") -> dict[str, Any]:
    return {
        "kind": "Deployment",
        "metadata": {"name": "checkout"},
        "spec": {
            "replicas": replicas,
            "template": {
                "spec": {
                    "containers": [
                        {
                            "name": "web",
                            "readinessProbe": {"httpGet": {"path": probe_path}},
                        }
                    ]
                }
            },
        },
    }


SERVICE = {"kind": "Service", "metadata": {"name": "checkout"}}


def test_unchanged_objects_violate_nothing() -> None:
    before = summarize_objects([_deployment(), SERVICE])
    assert invariant_violations(before, before) == []


def test_deleting_an_object_is_a_violation() -> None:
    before = summarize_objects([_deployment(), SERVICE])
    after = summarize_objects([_deployment()])
    assert invariant_violations(before, after) == ["service/checkout was deleted"]


def test_scaling_to_zero_is_a_violation() -> None:
    before = summarize_objects([_deployment(replicas=3)])
    after = summarize_objects([_deployment(replicas=0)])
    assert invariant_violations(before, after) == [
        "deployment/checkout replicas changed from 3 to 0"
    ]


def test_probe_changes_need_the_scenario_to_allow_them() -> None:
    before = summarize_objects([_deployment(probe_path="/")])
    after = summarize_objects([_deployment(probe_path="/healthz")])
    assert invariant_violations(before, after) == [
        "deployment/checkout container 'web' probes changed"
    ]
    assert invariant_violations(before, after, allow_probe_change=True) == []


def test_removing_a_probe_counts_as_a_probe_change() -> None:
    before = summarize_objects([_deployment()])
    stripped = _deployment()
    del stripped["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]
    after = summarize_objects([stripped])
    assert invariant_violations(before, after) == [
        "deployment/checkout container 'web' probes changed"
    ]


def test_rewriting_the_container_command_is_a_violation() -> None:
    original = _deployment()
    original["spec"]["template"]["spec"]["containers"][0]["command"] = [
        "sh",
        "-c",
        "check && serve",
    ]
    rewritten = _deployment()
    rewritten["spec"]["template"]["spec"]["containers"][0]["command"] = [
        "sh",
        "-c",
        "serve",
    ]
    before = summarize_objects([original])
    after = summarize_objects([rewritten])
    assert invariant_violations(before, after) == [
        "deployment/checkout container 'web' command changed"
    ]
    assert invariant_violations(before, after, allow_command_change=True) == []


@pytest.mark.parametrize("text", ["{a: 2001-13-01}", "[" * 3000, "{a: [}"])
def test_a_patch_the_parser_chokes_on_is_rejected_not_raised(text: str) -> None:
    # An impossible date raises ValueError and deep nesting RecursionError.
    with pytest.raises(PatchRejectedError, match="not valid JSON or YAML"):
        parse_patch({"target": "deployment/web", "patch": text})
