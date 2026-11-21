"""Scenario templates: load, draw parameters from a seed, and render.

A scenario directory holds `scenario.yaml` and `healthy.yaml`. Both may use
`{name}` placeholders for the parameters and constants the scenario declares.
"""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from triage.kinds import canonical_kind

if TYPE_CHECKING:
    from pathlib import Path

Tier = Literal["plain", "runbook", "docs", "hard", "healthy"]
SymptomKind = Literal[
    "pod_waiting_reason", "service_without_endpoints", "rollouts_complete"
]
Checks = dict[str, dict[str, Any]]

_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Patch(_Model):
    """A strategic merge patch the harness applies to set up the scenario."""

    target: str
    body: dict[str, Any]


class Expected(_Model):
    """The answer key."""

    status: Literal["fault_found", "no_fault"]
    category: str | None = None
    objects: tuple[str, ...] = ()
    detail: str = ""


class Symptom(_Model):
    """What the harness waits for before the agent starts."""

    wait_for: SymptomKind
    value: str | None = None
    timeout_seconds: int = 120


class PrivateImage(_Model):
    """An image the harness copies into the password-protected registry."""

    source: str
    name: str


class PullSecrets(_Model):
    """Pull secrets the harness creates in the namespace before the app."""

    valid: tuple[str, ...] = ()
    # Present in the namespace but rejected by the registry.
    revoked: tuple[str, ...] = ()


class Scenario(_Model):
    id: str
    tier: Tier
    report: str
    preload_images: tuple[str, ...] = ()
    private_images: tuple[PrivateImage, ...] = ()
    pull_secrets: PullSecrets = PullSecrets()
    inject: tuple[Patch, ...] = ()
    # Restart the Deployments after injecting, for faults in a ConfigMap that
    # pods only read at startup.
    restart_after_inject: bool = False
    # kind/name objects that are broken in the healthy state on purpose and
    # unrelated to the incident, as a red herring. The harness doesn't wait for
    # their rollouts, and a run is scored on whether it notices them.
    unrelated_faults: tuple[str, ...] = ()
    expected: Expected
    symptom: Symptom
    fix_check: Checks = Field(default_factory=dict)
    preserve_check: Checks = Field(default_factory=dict)
    # A known-good fix. The harness applies it to prove the scenario is solvable
    # and that its checks accept a correct fix.
    reference_fix: tuple[Patch, ...] = ()
    # True only when the probe itself is the fault.
    allow_probe_change: bool = False
    # True only when the container command itself is the fault.
    allow_command_change: bool = False
    # Filled in by load_scenario, not written in scenario.yaml.
    seed: int = 0
    params: dict[str, Any] = Field(default_factory=dict)
    manifest: str = ""

    @property
    def ignored_deployments(self) -> tuple[str, ...]:
        """Names of the unrelated Deployments, whose rollouts the harness skips."""
        pairs = (
            fault.strip().lower().partition("/") for fault in self.unrelated_faults
        )
        return tuple(
            name for kind, _, name in pairs if canonical_kind(kind) == "deployment"
        )

    @model_validator(mode="before")
    @classmethod
    def accept_ignore_rollouts(cls, data: Any) -> Any:
        """Read the older `ignore_rollouts: [name]` as Deployments in unrelated_faults.

        Saved run inputs from before the rename still load.
        """
        if isinstance(data, dict) and "ignore_rollouts" in data:
            data = dict(data)
            names = data.pop("ignore_rollouts") or []
            data.setdefault(
                "unrelated_faults", [f"deployment/{name}" for name in names]
            )
        return data

    @model_validator(mode="after")
    def answer_key_is_consistent(self) -> Self:
        if self.expected.status == "fault_found":
            if not (self.expected.category and self.expected.objects and self.inject):
                raise ValueError(
                    "a fault scenario needs a category, accepted objects and an injection"
                )
            if not self.fix_check:
                raise ValueError("a fault scenario needs a fix_check")
            if not self.reference_fix:
                raise ValueError("a fault scenario needs a reference_fix")
            if self.tier == "healthy":
                raise ValueError("the healthy tier can't expect a fault")
        else:
            if self.tier != "healthy":
                raise ValueError("only the healthy tier may expect no_fault")
            described = self.expected.category or self.expected.objects
            if self.fix_check or self.reference_fix or described:
                raise ValueError("a healthy control has no fault to describe or fix")
        if not self.preserve_check:
            raise ValueError("every scenario needs a preserve_check")
        return self


def render(text: str, values: dict[str, Any]) -> str:
    """Replace `{name}` placeholders. Unknown names are an error, not left in."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise ValueError(f"unknown placeholder '{{{name}}}'")
        return str(values[name])

    return _PLACEHOLDER.sub(replace, text)


def draw_params(raw: dict[str, Any], seed: int) -> dict[str, Any]:
    """Pick one value per parameter. The same seed always gives the same draw."""
    rng = random.Random(seed)
    params: dict[str, Any] = dict(raw.get("constants", {}))
    for name, choices in raw["params"].items():
        value = rng.choice(choices)
        if isinstance(value, dict):
            # A mapping sets several linked parameters in one draw, such as a
            # service together with the value that belongs to it.
            params.update(value)
        else:
            # A choice may refer to parameters drawn before it, such as "{app}-v2".
            params[name] = render(value, params) if isinstance(value, str) else value
    return params


def load_scenario(directory: Path, seed: int) -> Scenario:
    """Load one scenario template and render it for a seed."""
    text = (directory / "scenario.yaml").read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    params = draw_params(raw, seed)
    rendered = yaml.safe_load(render(text, params))
    for key in ("params", "constants"):
        rendered.pop(key, None)
    manifest = render((directory / "healthy.yaml").read_text(encoding="utf-8"), params)
    return Scenario(**rendered, seed=seed, params=params, manifest=manifest)


def discover(root: Path) -> list[Path]:
    """Every scenario directory under root, in a stable order."""
    return sorted(path.parent for path in root.rglob("scenario.yaml"))
