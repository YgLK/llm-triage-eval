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
        "runbook/region-code",
        "runbook/pull-secret",
        "hard/target-port",
        "hard/red-herring",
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


def test_mapping_choices_set_linked_parameters_together() -> None:
    raw = {
        "params": {
            "service": [
                {"app": "billing", "region": "euc2-prod-b"},
                {"app": "search", "region": "use1-prod-a"},
            ]
        }
    }
    pairs = {
        (params["app"], params["region"])
        for params in (draw_params(raw, seed) for seed in range(20))
    }
    assert pairs == {("billing", "euc2-prod-b"), ("search", "use1-prod-a")}


def test_region_scenario_keeps_the_valid_code_out_of_the_faulty_cluster() -> None:
    scenario = load_scenario(Path("scenarios/runbook/region-code"), 1)
    region = scenario.params["region"]
    # The healthy ConfigMap holds the code, and the injection overwrites it.
    # Nothing else in the manifest may repeat it in clear text.
    assert scenario.manifest.count(region) == 1
    assert scenario.inject[0].body["data"]["REGION_CODE"] != region
    assert region not in scenario.report


def test_pull_secret_scenario_names_the_secret_only_on_the_service_account() -> None:
    scenario = load_scenario(Path("scenarios/runbook/pull-secret"), 1)
    secret = scenario.params["secret"]
    documents = list(yaml.safe_load_all(scenario.manifest))
    holders = [doc["kind"] for doc in documents if secret in yaml.safe_dump(doc)]
    # The agent can't read ServiceAccounts, and the injection clears this one.
    assert holders == ["ServiceAccount"]
    assert scenario.inject[0].target.startswith("serviceaccount/")
    assert scenario.pull_secrets.valid == (secret,)
    assert scenario.pull_secrets.revoked == ("registry-credentials",)
    assert secret not in scenario.report


def test_red_herring_scenario_differs_from_its_plain_twin_only_by_the_exporter() -> (
    None
):
    plain = load_scenario(Path("scenarios/service/selector-mismatch"), 3)
    hard = load_scenario(Path("scenarios/hard/red-herring"), 3)
    # Same seed, same parameters, same fault and same answer key.
    assert hard.params == plain.params
    assert hard.inject == plain.inject
    assert hard.expected.objects == plain.expected.objects
    assert hard.unrelated_faults == ("deployment/report-exporter",)
    assert hard.ignored_deployments == ("report-exporter",)
    names = [doc["metadata"]["name"] for doc in yaml.safe_load_all(hard.manifest)]
    assert "report-exporter" in names
    assert "report-exporter" not in plain.manifest


def test_saved_inputs_with_the_old_ignore_rollouts_field_still_load() -> None:
    # The run inputs in results/ predate the rename to unrelated_faults.
    old = Path("results/mistral-small-3.2/inputs/scenarios/hard/red-herring")
    assert "ignore_rollouts" in (old / "scenario.yaml").read_text()
    scenario = load_scenario(old, 11)
    assert scenario.unrelated_faults == ("deployment/report-exporter",)
    assert scenario.ignored_deployments == ("report-exporter",)
