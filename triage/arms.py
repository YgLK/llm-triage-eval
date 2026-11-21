"""The arms of the evaluation: what each one gives the agent, or what replaces it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Arm:
    """One way to produce a diagnosis and a fix for a scenario.

    `agent` arms run the model with the cluster tools plus the sources they
    name. `rules` diagnoses with fixed rules and proposes no fix. `reference`
    skips diagnosis and applies the scenario's own fix.
    """

    name: str
    kind: Literal["agent", "rules", "reference"] = "agent"
    runbooks: bool = False
    docs: bool = False

    @property
    def uses_model(self) -> bool:
        return self.kind == "agent"


CLUSTER = Arm("cluster")
CLUSTER_RUNBOOKS = Arm("cluster+runbooks", runbooks=True)
CLUSTER_DOCS = Arm("cluster+docs", docs=True)
ALL = Arm("all", runbooks=True, docs=True)
# A rule-based baseline with no model. Not part of the default arms.
RULES = Arm("rules", kind="rules")
REFERENCE = Arm("reference", kind="reference")

AGENT_ARMS = (CLUSTER, CLUSTER_RUNBOOKS, CLUSTER_DOCS, ALL)
# The two docs arms call Context7, which has a monthly call limit, so they run
# only when asked for.
DEFAULT_ARMS = (CLUSTER, CLUSTER_RUNBOOKS)
# What --arms accepts. The reference arm is chosen with --reference-fix.
SELECTABLE_ARMS = (*AGENT_ARMS, RULES)
_BY_NAME = {arm.name: arm for arm in (*AGENT_ARMS, RULES, REFERENCE)}

TIER_ORDER = ("plain", "runbook", "docs", "hard", "healthy")


def arm_named(name: str) -> Arm:
    """The arm a saved result names. Raises ValueError for an unknown name."""
    try:
        return _BY_NAME[name]
    except KeyError:
        raise ValueError(f"unknown arm '{name}'") from None
