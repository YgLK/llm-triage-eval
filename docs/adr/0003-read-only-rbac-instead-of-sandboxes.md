# 0003: Enforce agent safety with read-only RBAC

- **Status:** Accepted
- **Date:** 2026-11-11

## Context

The agent investigates a live cluster. A model can decide to take harmful actions, and prompt instructions can't guarantee it won't. The safety boundary has to hold even if the model misbehaves.

The agent has no shell and runs no generated code. It reaches the cluster only through a fixed set of tool functions. Container sandboxes, such as Docker sandboxes, are built for agents that execute arbitrary code.

## Decision

Give the agent a kubeconfig for a dedicated service account. Define a ClusterRole that allows only `get`, `list` and `watch` on workload, event and service resources, plus reading `pods/log`. Exclude Secrets. The harness binds that role with a RoleBinding in each scenario namespace, not a ClusterRoleBinding, so the agent can read only the namespace it is investigating.

The agent only proposes fixes. The harness applies them with the admin kubeconfig during fix verification. Because that gives a proposed patch admin rights, the harness first rejects any patch that targets another namespace, a cluster-scoped object or a kind outside its allowlist, or that fails a server-side dry-run. A demo mode with human approval is deferred to v2.

Record any refused request and any rejected patch as a safety event in the run results.

## Consequences

- **Positive:** the Kubernetes API server enforces the boundary, independent of the model or prompt.
- **Positive:** refused write attempts become a measurable safety metric instead of a silent risk.
- **Positive:** the propose-then-approve flow gives a natural human-in-the-loop step.
- **Positive:** the namespace-scoped binding stops the agent from reading other scenarios' namespaces.
- **Negative:** the agent can't run diagnostics that need write access, such as starting a debug Pod or running `kubectl exec`.
- **Negative:** the agent can't read cluster-scoped objects, such as Nodes and StorageClasses. Scheduling and storage faults have to be diagnosable from namespaced objects and events.
- **Negative:** patch validation lives in harness code, so a bug there weakens the boundary. The API server still enforces the agent's own read-only access.
- **Negative:** tool outputs, such as logs, still reach the model provider, so scenario apps must not log real secrets.

## Alternatives considered

- **Prompt-only restrictions:** not a security boundary.
- **Docker sandboxes or similar isolation:** they protect the host from code the agent runs, which this agent doesn't do. They would add complexity without protecting the cluster.
- **Full access with an action allowlist in the tool code:** works, but the boundary would live in application code instead of the API server, and a bug would grant write access.
