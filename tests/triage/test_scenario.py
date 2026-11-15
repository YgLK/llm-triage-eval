"""Offline tests for scenario templates: no cluster and no model calls."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from triage.scenario import Scenario, discover, draw_params, load_scenario, render

SCENARIOS = discover(Path("scenarios"))


def test_scenarios_are_discovered() -> None:
    ids = {load_scenario(directory, 1).id for directory in SCENARIOS}
    assert {
        "image-pull/wrong-tag",
        "service/selector-mismatch",
        "healthy/steady",
        "healthy/recent-rollout",
    } <= ids


@pytest.mark.parametrize("directory", SCENARIOS, ids=str)
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_scenario_renders_without_placeholders(directory: Path, seed: int) -> None:
    scenario = load_scenario(directory, seed)
    dumped = scenario.model_dump_json()
    assert "{app}" not in dumped
    assert "{" not in scenario.report
    kinds = [doc["kind"] for doc in yaml.safe_load_all(scenario.manifest)]
    assert "Deployment" in kinds
    assert scenario.id == str(directory.relative_to("scenarios"))


@pytest.mark.parametrize("directory", SCENARIOS, ids=str)
def test_same_seed_gives_same_scenario(directory: Path) -> None:
    assert load_scenario(directory, 7) == load_scenario(directory, 7)


def test_seeds_vary_parameters() -> None:
    directory = Path("scenarios/image-pull/wrong-tag")
    apps = {load_scenario(directory, seed).params["app"] for seed in range(20)}
    assert len(apps) > 1


def test_parameter_choices_can_refer_to_earlier_parameters() -> None:
    raw = {"params": {"app": ["checkout"], "label": ["{app}-v2"]}}
    assert draw_params(raw, 1) == {"app": "checkout", "label": "checkout-v2"}


def test_render_rejects_unknown_placeholders() -> None:
    assert render("deployment/{app}", {"app": "billing"}) == "deployment/billing"
    with pytest.raises(ValueError, match="unknown placeholder"):
        render("{nope}", {})


def test_namespace_is_not_part_of_a_scenario() -> None:
    # Namespace names are drawn by the harness, so a scenario can't leak its id.
    assert "namespace" not in Scenario.model_fields


def _fault_scenario(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "x/y",
        "tier": "plain",
        "report": "broken",
        "inject": [{"target": "deployment/a", "body": {"spec": {}}}],
        "expected": {
            "status": "fault_found",
            "category": "image_pull",
            "objects": ["deployment/a"],
        },
        "symptom": {"wait_for": "rollouts_complete"},
        "fix_check": {"deployment/a": {"rollout_complete": True}},
        "reference_fix": [{"target": "deployment/a", "body": {"spec": {}}}],
        "preserve_check": {"deployment/b": {"rollout_complete": True}},
    }
    base.update(overrides)
    return base


def test_fault_scenario_needs_fix_and_preserve_checks() -> None:
    Scenario.model_validate(_fault_scenario())
    with pytest.raises(ValueError, match="fix_check"):
        Scenario.model_validate(_fault_scenario(fix_check={}))
    with pytest.raises(ValueError, match="reference_fix"):
        Scenario.model_validate(_fault_scenario(reference_fix=[]))
    with pytest.raises(ValueError, match="preserve_check"):
        Scenario.model_validate(_fault_scenario(preserve_check={}))


def test_healthy_control_cannot_describe_a_fault() -> None:
    with pytest.raises(ValueError, match="healthy tier"):
        Scenario.model_validate(_fault_scenario(tier="healthy"))
    with pytest.raises(ValueError, match="only the healthy tier"):
        Scenario.model_validate(
            _fault_scenario(
                expected={"status": "no_fault"}, fix_check={}, reference_fix=[]
            )
        )
