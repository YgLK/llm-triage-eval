# Architecture decision records

Each record captures one decision: its context, the decision, its consequences and the alternatives considered. Records are not edited after acceptance. A changed decision gets a new record that supersedes the old one.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-context7-for-public-docs.md) | Use Context7 for public Kubernetes docs and keep an own index only for private knowledge | Accepted |
| [0002](0002-kind-namespace-per-scenario.md) | Run one kind cluster with one namespace per scenario | Accepted |
| [0003](0003-read-only-rbac-instead-of-sandboxes.md) | Enforce agent safety with read-only RBAC instead of sandboxes | Accepted |
| [0004](0004-injected-faults-as-answer-keys.md) | Use injected faults as answer keys | Accepted |
| [0005](0005-hand-written-agent-loop.md) | Write the agent loop by hand instead of using LangGraph | Accepted |

See [README.md](../../README.md) for the system overview and [TRIAGE_CASE_STUDY.md](../TRIAGE_CASE_STUDY.md) for the full evaluation.
