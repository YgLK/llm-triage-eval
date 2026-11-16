# Knowledge Base Index

## supportgraph

SupportGraph run notes and baseline findings.

| Article | Summary | Updated |
|---------|---------|---------|
| [Kubernetes Baseline](supportgraph/kubernetes-baseline.md) | Historical Smoke-10 results and generation variance; current review finds source extraction deletes notes and glossary content. Fix source fidelity and review labels before a new baseline. | 2026-10-15 |
| [Eval Expansion and Variance Attribution Tooling](supportgraph/eval-expansion-variance-tooling.md) | Static validation, candidate promotion, variance studies, and model compatibility. Both subsets pass after source-backed smoke corrections; permissive aliases and troubleshooting scope still need semantic review. | 2026-10-15 |
| [Kubernetes Recency and Context7 Check](supportgraph/kubernetes-recency-and-context7.md) | Without documents the model knows nothing about releases 1.35 to 1.37 and invents gate names; Context7 raises recent-release accuracy from 3/30 to 23/30, while the pinned corpus misses 1.37 and drops lifecycle metadata. Led to the incident triage redesign. | 2026-11-11 |
| [Incident Triage: Problems, Trade-offs and Decisions](supportgraph/incident-triage-decisions.md) | Why the triage project has its form: fix success over diagnosis accuracy, distractor runbooks, scenario leaks and how they were closed, fix validation and invariants, agent-loop and tooling problems. Final run (M7): runbook tier fix success 0/12 without runbooks, 18/18 with them; public docs add nothing; 20 of 23 predictions held. | 2026-11-16 |
| [ty Typecheck Cleanup Patterns](supportgraph/ty-typecheck-cleanup-patterns.md) | Memory aid for common ty failures in SupportGraph: mutable protocol members, `TypedDict` vs mutable `dict`, partial test fixtures, stale call signatures, erased async return types, and the preferred fixes. | 2026-07-02 |
| [RAG Dev Tools and Eval Diagnostics](supportgraph/rag-dev-tools-and-eval-diagnostics.md) | Dev-tool convention and diagnostic split for retrieval vs generation, with Plotly + UMAP embedding maps for corpus sanity and retrieval ablation showing Smoke-10 dense retrieval is strong, keyword-only is weaker, and hybrid rerank improves ranking quality. | 2026-07-08 |
