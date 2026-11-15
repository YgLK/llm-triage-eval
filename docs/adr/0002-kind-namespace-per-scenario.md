# 0002: Run one kind cluster with one namespace per scenario

- **Status:** Proposed
- **Date:** 2026-11-11

## Context

The evaluation needs a real Kubernetes API, many short-lived incidents, and a reset between them. It runs on one Mac (Apple M4 Pro, 24 GB of RAM) with Docker installed.

kind runs Kubernetes nodes as Docker containers. A single-node cluster needs roughly 1 to 2 GB of RAM. Creating a cluster takes about a minute, while creating and deleting a namespace takes seconds.

All planned faults are namespace-scoped: wrong image tags, missing pull secrets, oversized resource requests, PVCs pointing to a missing StorageClass, Service selector mismatches and failing probes.

## Decision

Create one kind cluster per evaluation run, with a pinned node image version. Give each scenario its own namespace, and delete it after scoring. Namespace names are opaque (`sc-<random>`), because a name derived from the scenario ID would leak the fault category to the agent. The harness owns the cluster lifecycle and holds the admin kubeconfig.

Scenarios run one at a time in v1, so resource contention can't differ between arms. App images are pinned by digest and preloaded with `kind load docker-image`, so registry rate limits can't cause pull failures that aren't the injected fault.

## Consequences

- **Positive:** a reset takes seconds, so a full run stays fast.
- **Positive:** independent namespaces would allow scenarios to run in parallel later. This is deferred to v2.
- **Positive:** it runs on one machine with no cloud account or cost.
- **Negative:** cluster-wide faults, such as node failures, are out of scope. This is recorded as a non-goal in the design.
- **Negative:** leftovers in shared cluster objects, such as a StorageClass, could leak between scenarios. Scenarios must not change cluster-scoped objects, and the harness checks for leftovers.
- **Negative:** a single-node cluster can't reproduce some multi-node scheduling behavior.

## Alternatives considered

- **A fresh cluster per scenario:** clean, but about a minute of setup each time, which makes repeats and multiple arms slow.
- **k3d or minikube:** both would work. kind was built for testing Kubernetes itself and runs upstream Kubernetes, which keeps behavior close to the docs the agent reads.
- **A managed cloud cluster:** realistic, but adds cost, credentials and a hosted dependency for no evaluation benefit.
- **Mocked API responses:** fast and deterministic, but the agent would no longer face real API behavior, which is what makes the evaluation credible.
