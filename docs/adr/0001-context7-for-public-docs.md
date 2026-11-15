# 0001: Use Context7 for public Kubernetes docs

- **Status:** Proposed
- **Date:** 2026-11-11

## Context

SupportGraph indexes a pinned snapshot of `kubernetes/website` in pgvector. A check on 2026-11-11 compared three ways of answering 30 questions about Kubernetes releases 1.35 to 1.37, using `deepseek/deepseek-v4-flash`:

- **No documents:** 3/30 correct. The model invented all ten recent feature gate names.
- **Context7 docs:** 23/30 correct.
- **Own index:** couldn't be tested fairly. Its snapshot is from 2026-07-16, before 1.37, so 7 of 20 recent gates are missing. Ingestion also drops feature gate stage and version metadata, so 0 of 466 feature gate chunks contain it.

Context7 indexes the same repository daily, includes release blog posts, and costs nothing on its free tier for public libraries, which allows 1,000 calls a month. It also has failure modes: it has no stable version pinning for this library beyond a few older snapshots, and in one case its context included an older release post, and the model answered with an outdated stage.

## Decision

Use Context7 as the source of public Kubernetes documentation. Call it as an agent tool, through MCP or its REST API, and cache every response with its library ID and update date.

Use SupportGraph's own index only for knowledge that no public tool has: team runbooks and past incident write-ups. Stop investing in freshness of the public docs corpus.

## Consequences

- **Positive:** the agent gets current docs without maintaining an ingestion pipeline for them.
- **Positive:** the own index has a clear purpose, private knowledge, which is where companies need their own retrieval.
- **Positive:** the evaluation can measure what each source adds by switching it off.
- **Negative:** results depend on an external service that changes daily. The cache only replays identical query strings, and the agent's queries vary between runs, so docs arms are not strictly reproducible. Reports record the snapshot dates and the cache hit rate.
- **Negative:** docs can mislead as well as help, as the outdated release post did. The evaluation reports scenarios that a docs arm fails and the cluster-only arm solves.
- **Negative:** free tier limits make uncached runs a budget to manage, and partial cache hits mean full eval runs spend calls too.
- **Negative:** the existing public-docs pipeline and its Q&A subsets become historical.

## Alternatives considered

- **Keep re-indexing public docs and fix ingestion.** It would close the gap only until the next release, duplicates Context7, and shows nothing that an off-the-shelf tool doesn't already do.
- **Use both for public docs and compare them.** Useful as a one-off measurement, but not worth maintaining as an architecture.
- **No docs source at all.** The recency check shows the model lacks recent knowledge, so docs are needed for faults that depend on recent behavior.
