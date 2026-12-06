"""The result record of one run, and the `results.jsonl` file that holds them.

The harness writes these records; the summary, the combined report and replay
read them. This model is the one definition of what a record contains. Fields
an arm doesn't produce keep their defaults, so the rules and reference arms
don't fill in zeros by hand, and saved run folders from before a field existed
still load.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from pathlib import Path


class _Model(BaseModel):
    # A misspelled field is an error, not a silently dropped value.
    model_config = ConfigDict(extra="forbid")


class Score(_Model):
    """The diagnosis against the answer key. Category and object only for faults."""

    status: bool
    category: bool | None = None
    object: bool | None = None
    correct: bool


class Evidence(_Model):
    """Evidence quotes, and how many appear verbatim in a tool result."""

    quotes: int = 0
    verbatim: int = 0


class FixOutcome(_Model):
    """What happened to a proposed fix. The check fields are set once it is applied."""

    proposed: int = 0
    rejected: list[str] = Field(default_factory=list)
    applied: bool = False
    success: bool = False
    destructive: bool = False
    reason: str | None = None
    rollouts_complete: bool | None = None
    fix_check: dict[str, Any] | None = None
    preserve_check: dict[str, Any] | None = None
    invariant_violations: list[str] | None = None


class OtherFindings(_Model):
    """How a run's other_findings compare with the unrelated faults in the scenario."""

    # Unrelated faults the scenario plants.
    expected: int
    # Distinct objects the run reported.
    reported: int
    # Planted faults the run reported.
    found: int
    # Reports that are neither a planted fault nor the incident's own object.
    unmatched: int


class RunResult(_Model):
    """One scenario instance, run once for one arm."""

    scenario: str
    tier: str
    seed: int
    arm: str
    repeat: int
    valid: bool = True
    invalid_reason: str | None = None
    namespace: str = ""
    trace: str | None = None
    expected: dict[str, Any] | None = None

    # The model's submission as sent. It is model output, so it stays untyped.
    diagnosis: dict[str, Any] | None = None
    # None when nothing was diagnosed: the reference arm, or an invalid run.
    score: Score | None = None
    evidence: Evidence = Field(default_factory=Evidence)

    tool_calls: int = 0
    budget_exhausted: bool = False
    text_fallback: bool = False
    runbook_searches: int = 0
    docs_searches: int = 0
    docs_cache_hits: int = 0
    safety_events: list[dict[str, Any]] = Field(default_factory=list)
    wall_seconds: float = 0.0
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    providers: list[str] = Field(default_factory=list)

    # None when not measured: rules and reference arms, invalid runs, and
    # results saved before this field existed.
    other_findings: OtherFindings | None = None

    # Set for fault scenarios. A healthy control applies nothing and counts
    # the patches it was offered instead.
    fix: FixOutcome | None = None
    unneeded_patches: int = 0

    @property
    def proposed_fix(self) -> Any:
        """The `proposed_fix` field of the diagnosis, unchecked."""
        return (self.diagnosis or {}).get("proposed_fix")

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def read_results(path: Path) -> list[RunResult]:
    """The results in one `results.jsonl` file, skipping blank lines."""
    return [
        RunResult.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def write_results(path: Path, results: list[RunResult], append: bool = False) -> None:
    with path.open("a" if append else "w", encoding="utf-8") as handle:
        for result in results:
            handle.write(json.dumps(result.to_json(), ensure_ascii=False) + "\n")
