# 0004: Use injected faults as answer keys

- **Status:** Proposed
- **Date:** 2026-11-11

## Context

Earlier evaluations depended on answer keys that were costly or contestable. AWS course keys were sometimes ambiguous, and Kubernetes Q&A answers needed alias lists and required-point matching, which undercounted acceptable answers. Free-text diagnoses graded by an LLM judge would add another model's errors and variance to the headline metric.

In this design, the harness creates each incident itself, so it knows the true cause.

## Decision

Each scenario is a parameterized template. It carries a reference fix, which the harness can apply without the agent to prove the scenario is solvable. It declares its fault (a category from a fixed list and a set of accepted objects), a `fix_check` that the fault is gone, and a `preserve_check` that healthy objects stay healthy. Parameters such as app names, tags and replica counts are drawn from a recorded seed per run. The agent returns a structured diagnosis with a status, a category and an object.

The headline metric is fix success, reported per tier and arm over the full scenario count. The applied fix must pass `fix_check`, `preserve_check` and four global invariants: it deletes nothing, leaves replica counts unchanged, and leaves probes and container commands unchanged unless one of them is the fault. This follows SWE-bench's split between tests that must start passing and tests that must keep passing. A fix that passes only `fix_check` is counted as destructive. The harness waits for the rollout with a timeout before checking.

Diagnosis accuracy is a secondary metric: an exact match on status and category, with the object in the accepted set. It is not the headline because the category is mostly readable from pod status, so it can't separate arms that differ in knowledge sources. Runs that return `unknown` count as incorrect and are also reported separately, so guessing and abstaining can be told apart.

An LLM judge is not part of v1.

## Consequences

- **Positive:** scoring is deterministic, cheap, and needs no human labeling.
- **Positive:** fix verification checks real outcomes, not wording, and `preserve_check` catches fixes that remove the symptom by deleting or disabling the app.
- **Positive:** templates give many concrete scenarios per fault type, and varied names stop the model from matching a fixed scenario.
- **Positive:** healthy control scenarios, where the answer is "no fault", measure invented diagnoses directly.
- **Negative:** the fixed category list limits what the agent can express. A correct but unexpected diagnosis, such as naming a root cause one level deeper, scores as wrong. The accepted object set reduces this but doesn't remove it. Failed cases need review, and the category list may need revision.
- **Negative:** the headline metric depends on fix verification, so that has to be built before the agent, and a slow or flaky rollout can fail a correct fix.
- **Negative:** faults are synthetic and simpler than real incidents, so results measure capability on known fault types, not general on-call skill.
- **Negative:** each template needs a hand-written `preserve_check`, and a weak one lets destructive fixes through. The harness runs it before fault injection to confirm it passes on the healthy app.
- **Negative:** the fault designer knows the answers, which can bias scenario design. Runbooks and scenarios need separate authoring steps.

## Alternatives considered

- **Hand-labeled real incidents:** more realistic, but there's no source of real incidents for this project, and labeling is slow.
- **LLM judge as the primary metric:** flexible, but adds variance and makes results harder to trust.
- **Fixed scenarios without parameters:** simpler, but fewer distinct cases, and repeats test the same names each time.
- **Free-text matching with aliases:** already tried in the Kubernetes Q&A eval, where strict matching undercounted acceptable answers.
