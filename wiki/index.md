# Knowledge Base Index

## triage

Incident triage design decisions, run findings, and the check that led to the project.

| Article | Summary | Updated |
|---------|---------|---------|
| [Incident Triage: Problems, Trade-offs and Decisions](triage/incident-triage-decisions.md) | Why the triage project has its form: fix success over diagnosis accuracy, distractor runbooks, scenario leaks and how they were closed, fix validation and invariants, agent-loop and tooling problems. M7 (DeepSeek V4.1 Flash): runbook tier 0/6 vs 6/6 tests (`pass^3`), public docs add nothing, 20 of 23 predictions held. M8 (Mistral Small 3.2 24B): ranking holds, 2 or 3 of 18 fault tests passed per arm, 59/72 healthy false alarms, 12 of 22 predictions held. An audit after M8 closed four ways malformed output could drop a run unscored; no score changed. | 2026-12-10 |
| [Kubernetes Recency and Context7 Check](triage/kubernetes-recency-and-context7.md) | Without documents the model knows nothing about releases 1.35 to 1.37 and invents gate names; Context7 raises recent-release accuracy from 3/30 to 23/30, while the pinned corpus misses 1.37 and drops lifecycle metadata. Led to the incident triage redesign. | 2026-11-11 |

## archive

The documentation Q&A project (SupportGraph), whose code is at the `v0-rag-qa` tag. Its raw sources sit in the git-ignored `raw/` folder and are local only.

| Article | Summary | Updated |
|---------|---------|---------|
| [Kubernetes Baseline](archive/kubernetes-baseline.md) | Historical Smoke-10 results and generation variance; current review finds source extraction deletes notes and glossary content. Fix source fidelity and review labels before a new baseline. | 2026-10-15 |
| [Eval Expansion and Variance Attribution Tooling](archive/eval-expansion-variance-tooling.md) | Static validation, candidate promotion, variance studies, and model compatibility. Both subsets pass after source-backed smoke corrections; permissive aliases and troubleshooting scope still need semantic review. | 2026-10-15 |
| [RAG Dev Tools and Eval Diagnostics](archive/rag-dev-tools-and-eval-diagnostics.md) | Dev-tool convention and diagnostic split for retrieval vs generation, with Plotly + UMAP embedding maps for corpus sanity and retrieval ablation showing Smoke-10 dense retrieval is strong, keyword-only is weaker, and hybrid rerank improves ranking quality. | 2026-07-08 |
| [ty Typecheck Cleanup Patterns](archive/ty-typecheck-cleanup-patterns.md) | Memory aid for common ty failures in SupportGraph: mutable protocol members, `TypedDict` vs mutable `dict`, partial test fixtures, stale call signatures, erased async return types, and the preferred fixes. | 2026-07-02 |
