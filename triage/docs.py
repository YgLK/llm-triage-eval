"""Public documentation search for the agent, with a disk cache.

The backend is swappable. Context7 is the one in use: it indexes the
Kubernetes website daily, so its answers change over time. Every response is
cached by library and query, which makes a repeated query reproducible and
keeps the free tier's call budget for new ones.

Usage:
    uv run python -m triage.docs "feature gate for container stop signals"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from triage.settings import CONTEXT7_API_KEY, Settings

CACHE_DIR = Path("outputs/triage/docs_cache")
CONTEXT7_URL = "https://context7.com/api/v2/context"
KUBERNETES_LIBRARY = "/kubernetes/website"
MAX_QUERY_CHARS = 500

DOCS_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_docs",
        "description": (
            "Search the current public Kubernetes documentation. Use it for how a "
            "Kubernetes feature behaves, especially in recent releases. It knows "
            "nothing about this cluster or this team."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to look up, as a short question or phrase.",
                },
            },
            "required": ["query"],
        },
    },
}


class DocsBackend(Protocol):
    """Anything that can answer a documentation query with text."""

    name: str

    def search(self, query: str) -> str: ...


class Context7Backend:
    """Context7's documentation context endpoint for one library."""

    def __init__(self, api_key: str, library: str = KUBERNETES_LIBRARY) -> None:
        self.name = f"context7:{library}"
        self._api_key = api_key
        self._library = library

    def search(self, query: str) -> str:
        response = httpx.get(
            CONTEXT7_URL,
            params={"libraryId": self._library, "query": query, "type": "txt"},
            headers={"Authorization": f"Bearer {self._api_key}"},
            timeout=60.0,
        )
        response.raise_for_status()
        return response.text


class DocsSearch:
    """The `search_docs` tool: a backend behind a disk cache."""

    def __init__(self, backend: DocsBackend, cache_dir: Path = CACHE_DIR) -> None:
        self._backend = backend
        self._cache_dir = cache_dir
        self.calls = 0
        self.cache_hits = 0

    def _cache_path(self, query: str) -> Path:
        key = hashlib.sha256(f"{self._backend.name}\n{query}".encode()).hexdigest()
        return self._cache_dir / f"{key[:32]}.json"

    def search(self, query: str) -> str:
        """Answer from the cache when this exact query was asked before."""
        query = " ".join(query.split())[:MAX_QUERY_CHARS]
        if not query:
            return "error: empty query"
        self.calls += 1
        path = self._cache_path(query)
        if path.exists():
            self.cache_hits += 1
            return str(json.loads(path.read_text(encoding="utf-8"))["text"])
        try:
            text = self._backend.search(query)
        except httpx.HTTPError as exc:
            return f"error: documentation search failed ({type(exc).__name__})"
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "backend": self._backend.name,
            "query": query,
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "text": text,
        }
        # Write then rename, so a run reading the same entry at the same time
        # never sees half a file.
        partial = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        partial.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        partial.replace(path)
        return text


def default_search() -> DocsSearch:
    """Context7 for the Kubernetes website, with the key from `.env`."""
    api_key = Settings.load().require("context7_api_key", CONTEXT7_API_KEY)
    return DocsSearch(Context7Backend(api_key))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    args = parser.parse_args()
    search = default_search()
    print(search.search(args.query)[:3000])
    print(f"\n[cache hit: {bool(search.cache_hits)}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
