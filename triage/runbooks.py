"""Private runbook index: chunk the runbooks, index them in pgvector, search.

Usage:
    uv run python -m triage.runbooks index
    uv run python -m triage.runbooks search "REGION_CODE is not a registered region"
    uv run python -m triage.runbooks check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlalchemy
import yaml
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_postgres import PGVector
from pydantic import SecretStr

from triage.settings import (
    OPENROUTER_API_KEY,
    POSTGRES_DSN,
    Settings,
    normalize_postgres_dsn,
)

RUNBOOK_DIR = Path("runbooks")
COLLECTION = "triage_runbooks"
TOP_K = 4

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)

SEARCH_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_runbooks",
        "description": (
            "Search the team's internal runbooks and incident reviews. Results show "
            "each document's environment and last update. Runbooks can be outdated "
            "or written for another service or environment, so check both."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to look for, such as an error message.",
                },
            },
            "required": ["query"],
        },
    },
}


@dataclass(frozen=True)
class RunbookChunk:
    chunk_id: str
    path: str
    title: str
    updated: str
    environment: str
    section: str
    text: str


def chunk_runbook(path: Path) -> list[RunbookChunk]:
    """Split one runbook into a chunk per `##` section.

    Text before the first section goes into its own chunk, so short runbooks
    without sections still produce one.
    """
    raw = path.read_text(encoding="utf-8")
    match = _FRONT_MATTER.match(raw)
    meta = yaml.safe_load(match.group(1)) if match else {}
    body = raw[match.end() :] if match else raw
    sections: list[tuple[str, list[str]]] = [("Overview", [])]
    for line in body.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif not line.startswith("# "):
            sections[-1][1].append(line)
    chunks = []
    for index, (section, lines) in enumerate(sections):
        text = "\n".join(lines).strip()
        if not text:
            continue
        chunks.append(
            RunbookChunk(
                chunk_id=f"{path.stem}#{index}",
                path=str(path),
                title=str(meta.get("title", path.stem)),
                updated=str(meta.get("updated", "unknown")),
                environment=str(meta.get("environment", "unknown")),
                section=section,
                text=text,
            )
        )
    return chunks


def load_chunks(directory: Path = RUNBOOK_DIR) -> list[RunbookChunk]:
    return [
        chunk
        for path in sorted(directory.glob("*.md"))
        for chunk in chunk_runbook(path)
    ]


def format_hit(chunk: RunbookChunk) -> str:
    """Render one search hit the way the agent sees it."""
    return (
        f"[{chunk.path} | {chunk.title} | section: {chunk.section} | "
        f"environment: {chunk.environment} | updated: {chunk.updated}]\n{chunk.text}"
    )


def _vectorstore() -> PGVector:
    settings = Settings.load()
    embeddings = OpenAIEmbeddings(
        model=settings.embedding_model,
        api_key=SecretStr(settings.require("openrouter_api_key", OPENROUTER_API_KEY)),
        base_url=settings.openrouter_base_url,
    )
    return PGVector(
        embeddings=embeddings,
        connection=normalize_postgres_dsn(
            settings.require("postgres_dsn", POSTGRES_DSN)
        ),
        collection_name=COLLECTION,
        use_jsonb=True,
        create_extension=True,
    )


def build_index(directory: Path = RUNBOOK_DIR) -> int:
    """Rebuild the runbook collection from scratch. Returns the chunk count."""
    chunks = load_chunks(directory)
    store = _vectorstore()
    store.delete_collection()
    store.create_collection()
    documents = [
        Document(
            # The title and section are embedded with the text, so a query for
            # a topic can match a chunk that only holds a table.
            page_content=f"{chunk.title}\n{chunk.section}\n{chunk.text}",
            metadata=chunk.__dict__,
        )
        for chunk in chunks
    ]
    store.add_documents(documents, ids=[chunk.chunk_id for chunk in chunks])
    return len(chunks)


def indexed_chunks() -> list[RunbookChunk]:
    """The chunks stored in the index. Search results are rendered from these."""
    settings = Settings.load()
    dsn = normalize_postgres_dsn(settings.require("postgres_dsn", POSTGRES_DSN))
    query = sqlalchemy.text(
        "SELECT e.cmetadata FROM langchain_pg_embedding e "
        "JOIN langchain_pg_collection c ON e.collection_id = c.uuid "
        "WHERE c.name = :name"
    )
    engine = sqlalchemy.create_engine(dsn)
    try:
        with engine.connect() as connection:
            rows = connection.execute(query, {"name": COLLECTION}).scalars().all()
    finally:
        engine.dispose()
    return sorted((RunbookChunk(**row) for row in rows), key=lambda c: c.chunk_id)


def chunks_sha(chunks: list[RunbookChunk]) -> str:
    """A hash of what the agent can be shown: every chunk's text and metadata."""
    ordered = sorted((chunk.__dict__ for chunk in chunks), key=lambda c: c["chunk_id"])
    return hashlib.sha256(json.dumps(ordered, sort_keys=True).encode()).hexdigest()[:12]


def index_problems(indexed: list[RunbookChunk], files: list[RunbookChunk]) -> list[str]:
    """Differences between the index and the chunks the files produce now."""
    stored = {chunk.chunk_id: chunk for chunk in indexed}
    current = {chunk.chunk_id: chunk for chunk in files}
    problems = [
        f"{cid} is not indexed" for cid in sorted(current.keys() - stored.keys())
    ]
    problems += [
        f"{cid} is indexed but no longer in the files"
        for cid in sorted(stored.keys() - current.keys())
    ]
    problems += [
        f"{cid} changed since it was indexed"
        for cid in sorted(current.keys() & stored.keys())
        if current[cid] != stored[cid]
    ]
    return problems


class RunbookSearch:
    """The `search_runbooks` tool, backed by the pgvector collection."""

    def __init__(self) -> None:
        self._store = _vectorstore()

    def search(self, query: str) -> str:
        hits = self._store.similarity_search(query, k=TOP_K)
        if not hits:
            return "no runbooks matched"
        return "\n\n".join(format_hit(RunbookChunk(**hit.metadata)) for hit in hits)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("index")
    commands.add_parser("check")
    search = commands.add_parser("search")
    search.add_argument("query")
    args = parser.parse_args()
    if args.command == "index":
        print(f"indexed {build_index()} chunks into '{COLLECTION}'")
    elif args.command == "check":
        indexed = indexed_chunks()
        problems = index_problems(indexed, load_chunks())
        print("\n".join(problems) or f"index matches the files ({chunks_sha(indexed)})")
        return 1 if problems else 0
    else:
        print(RunbookSearch().search(args.query))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
