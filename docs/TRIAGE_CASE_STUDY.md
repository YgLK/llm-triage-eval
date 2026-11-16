# What private runbooks and public docs add to a Kubernetes triage agent

> **Draft.** The final evaluation (M7) is running. Tables marked *pending M7* will be filled from that run. Everything else describes the method and the exploratory runs that came before it.

This study asks what each knowledge source adds to an agent that diagnoses a broken Kubernetes workload and proposes a fix. The sources are the live cluster, a team's private runbooks, and current public documentation. Each one can be switched off, and every run is scored by applying the proposed fix to a real cluster and checking the result.

It follows from an earlier result in this repository. In the [AWS study-assistant experiment](AWS_CASE_STUDY.md), retrieval over course slides did not improve answers, because the model already knew the material. That raised the question this study tests: retrieval should matter only where the knowledge is something the model can't already have.

## Experiment design

A harness injects one known fault into a namespace of a local kind cluster. The agent gets a short incident report and read-only tools, investigates, and returns a structured diagnosis with a proposed patch. The harness validates the patch, applies it, and checks the cluster.

**Scenarios.** Eight templates in four tiers, with names and values drawn from a seed per run.

| Tier | Scenario | Fault |
|---|---|---|
| Plain | `image-pull/wrong-tag` | An image tag that doesn't exist. |
| Plain | `service/selector-mismatch` | A Service selector that matches no pods. |
| Runbook | `runbook/region-code` | A config value the service rejects. The valid value is only in a runbook. |
| Runbook | `runbook/pull-secret` | Pods can't pull from a private registry. The pull secret's name is only in a runbook. |
| Hard | `hard/target-port` | A wrong Service `targetPort`. Pods are ready and endpoints exist. |
| Hard | `hard/red-herring` | The selector fault, next to an unrelated workload that crash-loops loudly. |
| Healthy | `healthy/steady` | Nothing is wrong. |
| Healthy | `healthy/recent-rollout` | Nothing is wrong, shortly after a normal rollout. |

**Arms.** The same agent and model with different tools.

| Arm | Cluster tools | Runbook search | Public docs search |
|---|---|---|---|
| `cluster` | yes | no | no |
| `cluster+runbooks` | yes | yes | no |
| `cluster+docs` | yes | no | yes |
| `all` | yes | yes | yes |

A fifth arm, `rules`, diagnoses with fixed rules and no model. It shows which diagnoses need an LLM at all.

**Runbooks.** Thirteen documents. Two hold the facts the runbook scenarios need. The rest are distractors: stale versions with old values, staging versions, an incident review that gives another service's value, and unrelated runbooks. Without distractors, the runbook arm would only show that a planted fact can be found.

**Scoring.** The headline metric is fix success: the patch is accepted, applied, makes the fault go away (`fix_check`), breaks nothing that was healthy (`preserve_check`), and respects four global rules. A fix may not delete anything, change replica counts, change probes, or change container commands. Diagnosis accuracy is a secondary metric, an exact match on status, category and object.

Fix success is the headline because diagnosis can't separate the arms. The fault category is mostly readable from pod status, so a runbook changes what the agent does about the fault, not what it calls it.

**Model.** `deepseek/deepseek-v4.1-flash-1017`, a dated snapshot, pinned to the DeepInfra provider at temperature 0, with a budget of 15 tool calls per incident.

**Predictions.** [Predicted results](design/m7-predictions.md) were committed before the final run. They are not blind: exploratory runs had been seen. The final run uses seeds that no earlier run used, and executes from a git worktree pinned to the commit that holds the predictions.

## Engineering boundaries

- **The agent can't change the cluster.** Its service account has `get`, `list` and `watch` on workload resources in one namespace, and no access to Secrets. The API server enforces this, not the prompt. Before each run the harness asks the API server to confirm it.
- **The harness applies fixes, so it validates them first.** Only four kinds can be patched, the target must be a plain object name in the scenario's namespace, and every patch passes a server-side dry-run. Otherwise read-only access would mean little, because the agent's patch runs with admin rights.
- **Scenarios are validated before the agent sees them.** `preserve_check` must pass on the healthy app, and `fix_check` must fail with the fault present. Each fault scenario also carries a reference fix that the harness can apply without a model, which proves the scenario is solvable and that its checks accept a correct fix.
- **The answer is kept out of the cluster.** Kubernetes keeps history in several places: old ReplicaSets, running pods and the `last-applied-configuration` annotation. The runbook scenarios use ConfigMap values, a ServiceAccount, the `Recreate` strategy and server-side apply so the needed fact is in the runbook and nowhere else. For `runbook/pull-secret`, a read of everything the agent's tools return did not contain the secret's name.
- **Shortcuts are closed.** Scaling to zero, rewriting the service's own validation, swapping a private image for a public one and changing the pull policy are each caught by a check or a global rule, and each was verified on the live cluster.

## Results

*Pending M7.* Fix success by tier and arm, out of 18 runs per cell (6 for the arms without runbooks on the runbook tier):

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | pending | pending | pending | pending |
| Runbook | pending | pending | pending | pending |
| Hard | pending | pending | pending | pending |

*Pending M7:* diagnosis accuracy by tier and arm, healthy-control false alarms, stability per scenario (`pass^k`), the rules baseline, and each prediction next to its outcome.

## What the exploratory runs showed

These runs shaped the design and the predictions. They are small, and several used an earlier model, so they are context and not results.

- **Runbooks change the fix, not the diagnosis.** On the runbook tier, the cluster-only arm diagnosed correctly and never produced a working fix. With runbooks it usually did. Four arms, 4 runs per cell, on the current model: 0/4, 4/4, 0/4 and 3/4.
- **Public docs changed nothing.** The docs arm matched the cluster-only arm in every cell. The agent searched the docs in 9 of 32 runs that had the tool, against 44 runbook searches in the same number of runs. No scenario could be built where public docs were needed for the fix: when a feature gate is off, the API server drops the field, so the agent never sees it, and a generic fix works anyway.
- **Without the fact, the agent guesses.** It did not answer `unknown`. It proposed the conventional secret name `regcred`, and on the region scenario it tried to rewrite the digest the service validates against. That attempt failed only because the model couldn't compute a SHA-256.
- **The stale runbook sometimes wins.** On `runbook/pull-secret` the agent proposed the revoked secret from the outdated runbook in 3 of 9 runs, on the earlier model. Runs that searched once chose it; runs that searched twice usually chose the current one.
- **Rules match the agent on the label and can't do the rest.** With no model, fixed rules got 18 of 24 diagnoses right: every plain, runbook and healthy case, and neither hard one. They can't read the incident report, so the red herring fools them, and they propose no fix.
- **The hard tier isn't hard for this model.** Both hard scenarios were solved in every exploratory run. The red herring cost about two extra tool calls and never changed the answer.
- **Nine runs per cell is not enough.** On the earlier model, the same scenario and arm gave 9/9, then 3/9, then 6/9 across three runs. An A/B then showed that one change, warning the agent that its tool budget was running out, caused much of the drop.

The [decisions article](../wiki/supportgraph/incident-triage-decisions.md) records each of these in more detail, with the harness bugs the runs exposed.

## Reproduce and inspect

Requirements: Docker, kind, kubectl within one minor version of the cluster, an OpenRouter key, and a Context7 key for the docs arms.

```bash
docker compose up -d postgres
uv run python -m triage.runbooks index
uv run python -m triage.harness --reference-fix --seeds 1
uv run python -m triage.harness --seeds 1 --only image-pull
```

The first harness command applies every scenario's reference fix and calls no model. The second runs the agent on one scenario. Each evaluation writes a folder under `outputs/dev_tools/triage/runs/` with a manifest (model, provider, git commit, node image), one result per run, one trace per run and a Markdown summary. A trace holds every model message, tool call and tool result as the model received it.

## Limits

- **One model, one provider.** A source effect can't be fully separated from a model effect. The earlier model failed in ways this one doesn't, so the results describe this model.
- **The runbook effect is partly true by construction.** The scenarios hide the needed fact from the cluster, so an agent without the runbook can't succeed. The results that are not guaranteed are whether the agent picks the right runbook among distractors, what it does when it lacks the fact, and whether an extra source ever hurts.
- **Self-written runbooks.** The runbooks and the scenarios have the same author. Writing runbooks first reduces this bias and does not remove it.
- **Two templates per tier.** Per-tier numbers are a case study. No confidence intervals are reported, because a bootstrap over two templates says nothing.
- **Synthetic faults.** Each scenario has one injected fault in a small namespace. Real incidents are messier, and the results measure capability on known fault types.
- **Docs arms are not reproducible.** The documentation index changes daily, and the agent's queries vary, so the cache rarely hits.
- **Not blind.** The predictions were written after exploratory runs.
