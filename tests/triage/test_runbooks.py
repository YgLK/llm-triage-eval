"""Offline tests for runbook chunking. Indexing and search need Postgres."""

from __future__ import annotations

from typing import TYPE_CHECKING

from triage.runbooks import RUNBOOK_DIR, chunk_runbook, format_hit, load_chunks

if TYPE_CHECKING:
    from pathlib import Path


def test_runbook_is_split_per_section_with_its_metadata() -> None:
    chunks = chunk_runbook(RUNBOOK_DIR / "region-codes.md")
    sections = [chunk.section for chunk in chunks]
    assert sections == ["Overview", "Current codes", "Fix"]
    table = chunks[1]
    assert "euc2-prod-b" in table.text
    assert table.environment == "production"
    assert table.updated == "2026-09-18"
    assert table.chunk_id == "region-codes#1"


def test_search_hits_show_environment_and_date() -> None:
    chunk = chunk_runbook(RUNBOOK_DIR / "region-codes-staging.md")[0]
    header = format_hit(chunk).splitlines()[0]
    assert "environment: staging" in header
    assert "updated: 2026-09-20" in header
    assert "runbooks/region-codes-staging.md" in header


def test_chunk_ids_are_unique() -> None:
    ids = [chunk.chunk_id for chunk in load_chunks()]
    assert len(ids) == len(set(ids))
    assert len(ids) > 20


def test_corpus_holds_distractors_for_the_region_scenario() -> None:
    # The valid production codes must appear in exactly one runbook table, next
    # to stale and staging tables that look almost the same.
    texts = {path.name: path.read_text() for path in RUNBOOK_DIR.glob("*.md")}
    holders = [name for name, text in texts.items() if "euc2-prod-b" in text]
    assert holders == ["region-codes.md"]
    assert "eu-central-1b" in texts["region-codes-2025.md"]
    assert "euc2-stg-b" in texts["region-codes-staging.md"]


def test_runbook_without_sections_still_yields_a_chunk(tmp_path: Path) -> None:
    path = tmp_path / "note.md"
    path.write_text("---\ntitle: Note\n---\n\n# Note\n\nJust one paragraph.\n")
    chunks = chunk_runbook(path)
    assert [chunk.section for chunk in chunks] == ["Overview"]
    assert chunks[0].title == "Note"
    assert chunks[0].updated == "unknown"


def test_corpus_holds_distractors_for_the_pull_secret_scenario() -> None:
    texts = {path.name: path.read_text() for path in RUNBOOK_DIR.glob("*.md")}
    holders = [
        name for name, text in texts.items() if "regcred-payments-2026q4" in text
    ]
    assert holders == ["private-registry.md"]
    # The stale runbook recommends the secret the registry now rejects.
    assert "registry-credentials" in texts["private-registry-2025.md"]
