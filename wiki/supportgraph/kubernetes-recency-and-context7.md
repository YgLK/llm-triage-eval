# Kubernetes Recency and Context7 Check

> Sources: local feasibility runs, 2026-11-11 (`raw/kubernetes-feasibility/`, git-ignored)
> Updated: 2026-11-11

## Overview

The Kubernetes Q&A baseline asks about stable concepts that models already know. A 36-question check built from `kubernetes/website` feature gate metadata for releases 1.35 to 1.37 measured what `deepseek/deepseek-v4-flash` knows without documents, with Context7 docs, and what the pinned SupportGraph corpus contains.

## Results

| Questions | No documents | With Context7 (`/kubernetes/website`) |
|---|---|---|
| Recent gate names (10) | 0 | 10 |
| Recent introduction versions (10) | 0 | 5 |
| Stage as of 1.37 for recently stable gates (10) | 3 | 8 |
| Older gate names (3) | 3 | 3 |
| Older introduction versions (3) | 0 | 1 |

Without documents, the model invented all ten recent gate names, several with high confidence. Version questions are a weak memory test, because it also missed all three older versions.

The name questions were easy for retrieval: each question used the gate's own description, which nearly matches the page text. With Context7, the model answered "beta" for `DRAAdminAccess`, which is stable as of 1.37. Its context held the 1.33 and 1.34 release posts, which describe the feature as alpha and beta, while the current docs page showed only an unrendered `feature-state` shortcode instead of the stage.

## SupportGraph corpus gaps

- The corpus pin `7ff168f` (2026-07-16) predates the 1.37 release. 7 of the 20 recent gates are missing.
- None of the 466 indexed feature gate chunks contain stage or version metadata, because ingestion drops the page front matter. Lifecycle questions are unanswerable from the index.
- 4 gate pages exist in the raw docs without their name appearing in any chunk. The cause hasn't been confirmed.

Context7 also returned lifecycle tables for only 3 of 26 stage and version questions. It answered from prose and release posts instead.

## Decision

Re-indexing public docs duplicates Context7 with staler data. The project is being redesigned as an incident triage agent that uses Context7 for public docs and an own index only for private runbooks. See `docs/design/incident-triage.md` and `docs/adr/0001-context7-for-public-docs.md`.

## Limits

One model, one run, 36 questions, all from feature gate pages. Name-from-description questions can be ambiguous when gates have similar descriptions.
