"""Offline tests for the docs search cache. No network calls."""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

from triage.docs import DocsSearch

if TYPE_CHECKING:
    from pathlib import Path


class FakeBackend:
    name = "fake"

    def __init__(self) -> None:
        self.queries: list[str] = []

    def search(self, query: str) -> str:
        self.queries.append(query)
        return f"docs about {query}"


class BrokenBackend:
    name = "broken"

    def search(self, query: str) -> str:
        raise httpx.ConnectError(f"no route for {query}")


def test_repeated_query_is_served_from_the_cache(tmp_path: Path) -> None:
    backend = FakeBackend()
    search = DocsSearch(backend, tmp_path)
    first = search.search("pod readiness gates")
    second = search.search("pod readiness gates")
    assert first == second == "docs about pod readiness gates"
    assert backend.queries == ["pod readiness gates"]
    assert (search.calls, search.cache_hits) == (2, 1)


def test_cache_survives_a_new_search_object(tmp_path: Path) -> None:
    DocsSearch(FakeBackend(), tmp_path).search("init containers")
    backend = FakeBackend()
    again = DocsSearch(backend, tmp_path)
    assert again.search("init containers") == "docs about init containers"
    assert backend.queries == []
    assert again.cache_hits == 1


def test_whitespace_differences_share_a_cache_entry(tmp_path: Path) -> None:
    backend = FakeBackend()
    search = DocsSearch(backend, tmp_path)
    search.search("image  pull\n secrets")
    search.search("image pull secrets")
    assert backend.queries == ["image pull secrets"]


def test_different_queries_are_not_shared(tmp_path: Path) -> None:
    backend = FakeBackend()
    search = DocsSearch(backend, tmp_path)
    search.search("liveness probe")
    search.search("readiness probe")
    assert len(backend.queries) == 2
    assert search.cache_hits == 0


def test_backend_failure_becomes_a_tool_error_and_is_not_cached(tmp_path: Path) -> None:
    search = DocsSearch(BrokenBackend(), tmp_path)
    assert search.search("anything").startswith("error: documentation search failed")
    assert not list(tmp_path.iterdir())


def test_empty_query_is_rejected(tmp_path: Path) -> None:
    assert DocsSearch(FakeBackend(), tmp_path).search("   ") == "error: empty query"
