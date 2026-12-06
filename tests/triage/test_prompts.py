"""The prompt version label must name the exact text the model is given."""

from __future__ import annotations

from typing import Any

from triage import prompts
from triage.harness import prompt_sha, prompt_text

# One entry per prompt version, never edited once a run has used it.
# v1: the DeepSeek V4.1 Flash and Mistral Small 3.2 runs.
PROMPT_HASHES = {
    "v1": "3c64924c027c",
    # v2: asks for unrelated broken objects in other_findings.
    "v2": "62c040bf89ab",
}


def test_prompt_version_matches_the_prompt_text() -> None:
    assert prompts.PROMPT_VERSION in PROMPT_HASHES, (
        "add the new version and its hash to PROMPT_HASHES"
    )
    assert prompt_sha(prompt_text()) == PROMPT_HASHES[prompts.PROMPT_VERSION], (
        "the prompt or a tool schema changed: bump PROMPT_VERSION in "
        "triage/prompts.py and add the new hash to PROMPT_HASHES"
    )


def test_changing_a_prompt_changes_the_hash(monkeypatch: Any) -> None:
    before = prompt_sha(prompt_text())
    monkeypatch.setattr(prompts, "SYSTEM_PROMPT", prompts.SYSTEM_PROMPT + " Be brief.")
    assert prompt_sha(prompt_text()) != before
