"""Offline tests for runbook chunking. Indexing and search need Postgres."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from triage.runbooks import (
    RUNBOOK_DIR,
    RunbookChunk,
    StoredIndex,
    chunk_runbook,
    chunks_sha,
    embedded_text,
    format_hit,
    index_problems,
    load_chunks,
)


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


MODEL = "openai/text-embedding-3-small"
RETRIEVAL = {"embedding_model": MODEL, "top_k": 4, "distance": "cosine"}


def _index(
    chunks: list[RunbookChunk],
    retrieval: dict[str, Any] | None = None,
    embedded: dict[str, str] | None = None,
) -> StoredIndex:
    texts = {chunk.chunk_id: embedded_text(chunk) for chunk in chunks}
    built = RETRIEVAL if retrieval is None else retrieval
    return StoredIndex(
        chunks=chunks, embedded=texts | (embedded or {}), retrieval=built
    )


def test_index_problems_name_each_difference() -> None:
    files = load_chunks()
    assert index_problems(_index(files), files, RETRIEVAL) == []
    edited = replace(files[0], text=files[0].text + " edited")
    stale = [edited, *files[2:]]
    assert index_problems(_index(stale), files, RETRIEVAL) == [
        f"{files[1].chunk_id} is not indexed",
        f"{files[0].chunk_id} changed since it was indexed",
    ]
    assert index_problems(_index(files), files[1:], RETRIEVAL) == [
        f"{files[0].chunk_id} is indexed but no longer in the files"
    ]
    assert chunks_sha(stale) != chunks_sha(files)
    assert chunks_sha(list(reversed(files))) == chunks_sha(files)


def test_index_problems_catch_stale_vectors_and_another_model() -> None:
    files = load_chunks()
    old_vector = _index(files, embedded={files[0].chunk_id: "old text"})
    assert index_problems(old_vector, files, RETRIEVAL) == [
        f"{files[0].chunk_id} was embedded from different text"
    ]
    other = RETRIEVAL | {"embedding_model": "other/model", "top_k": 8}
    assert index_problems(_index(files, other), files, RETRIEVAL) == [
        f"the index was built with embedding_model other/model, but queries use {MODEL}",
        "the index was built with top_k 8, but queries use 4",
    ]
    unrecorded = {"embedding_model": MODEL, "top_k": None, "distance": None}
    assert index_problems(_index(files, unrecorded), files, RETRIEVAL) == [
        "the index does not record its top_k",
        "the index does not record its distance",
    ]


def test_a_run_with_runbooks_stops_when_the_index_is_stale(monkeypatch) -> None:
    import triage.harness as harness
    from triage.arms import CLUSTER_RUNBOOKS

    files = load_chunks()
    monkeypatch.setattr(harness.runbooks, "read_index", lambda: _index(files[1:]))
    started = []
    monkeypatch.setattr(harness.cluster, "ensure_cluster", lambda: started.append(1))
    with pytest.raises(harness.StaleRunbookIndexError, match="is not indexed"):
        harness.run(
            [Path("scenarios/healthy/steady")],
            [1],
            1,
            harness.ModelConfig(model="m", api_key="k", base_url="http://x"),
            arms=(CLUSTER_RUNBOOKS,),
        )
    assert not started
