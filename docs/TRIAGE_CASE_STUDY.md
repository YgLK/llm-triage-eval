# What private runbooks and public docs add to a Kubernetes triage agent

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

`all` is the arm with every source switched on: cluster tools, runbook search and docs search.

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

The final run (M7) has 263 scored agent runs on seeds 11, 12 and 13, plus 24 runs of the rules baseline. One agent run is invalid and is not scored (see [The invalid run](#the-invalid-run)). All runs used one model on one provider, from the commit that holds the predictions.

### Fix success

Successful fixes by tier and arm. A cell has 18 runs, except the runbook tier without runbooks, which has 6 by design, and the runbook tier in `all`, which lost one run.

The `all` cell on the runbook tier is the one number here that depends on a limit of the scorer. Replayed with that limit lifted, it is 17/17. See [Why `all` scored below `cluster+runbooks`](#why-all-scored-below-clusterrunbooks).

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` (cluster + runbooks + docs) |
|---|---|---|---|---|
| Plain | 18/18 | 18/18 | 18/18 | 17/18 |
| Runbook | 0/6 | 18/18 | 0/6 | 14/17 |
| Hard | 18/18 | 18/18 | 18/18 | 17/18 |

### Diagnosis accuracy

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` (cluster + runbooks + docs) | `rules` |
|---|---|---|---|---|---|
| Plain | 18/18 | 18/18 | 18/18 | 18/18 | 6/6 |
| Runbook | 6/6 | 18/18 | 6/6 | 16/17 | 6/6 |
| Hard | 18/18 | 18/18 | 18/18 | 18/18 | 0/6 |
| Healthy | 18/18 | 18/18 | 18/18 | 18/18 | 6/6 |

### What the run shows

- **Runbooks decide the fix on the runbook tier, and nothing else moves.** Without runbook search the agent fixed 0 of 12 runbook incidents. With it, 18 of 18. Diagnosis was correct in all 12 of the failed runs, so the agent knew what was wrong and lacked the value to fix it.
- **The agent picked the right runbook every time.** In `cluster+runbooks` it never proposed the revoked secret or an old region code, in 18 runs. It searched the runbooks two or three times per incident.
- **Public docs alone changed nothing.** `cluster+docs` equals `cluster` in every tier. The agent searched the docs in 47 of the 131 runs that had the tool, and never on a healthy control.
- **Without the fact, the agent guesses and never says so.** None of the 12 runs without runbooks answered `unknown`. On the pull secret it proposed conventional names such as `registry-credentials` and `regcred`. On the region code it guessed a value in 3 runs, used a pre-migration code in 2, and in 1 tried to rewrite the digest the service validates against. That attempt was rejected.
- **No false alarms.** All 72 healthy-control runs answered `no_fault` and proposed no patch. 67 of them used the full budget of 15 tool calls before saying so.
- **No destructive fix, and no shortcut got through.** One bypass was attempted and caught. The agent asked for something RBAC refuses 89 times, mostly Secrets and ServiceAccounts.
- **Evidence is mostly quoted, not invented.** 1,919 of 2,190 evidence quotes appear verbatim in a tool result the agent received.
- **The rules baseline matches the agent on the easy labels only.** It got 18 of 24 diagnoses right: every plain, runbook and healthy case, and no hard one. It proposes no fix.

### Why `all` scored below `cluster+runbooks`

The `all` arm has all 5 failed fixes among the arms that could succeed. They have two causes, and neither is a wrong fix.

**Three rejected fixes on `runbook/pull-secret`.** In each, the agent proposed two patches with the correct secret name: one on the Deployment and one on the ServiceAccount. The harness can patch four kinds, and ServiceAccount is not one of them. One rejected patch rejects the whole fix. The Deployment patch in those runs is identical to the one that succeeded in every other run.

The ServiceAccount is where the fault was injected, so the second patch is arguably the more complete fix. This is a scoring rule of the harness and not evidence that docs mislead the agent. The same two-patch shape appears without any docs tool: in 2 of 3 `cluster` runs on this scenario. It appears in 3 of 8 `all` runs and in 0 of 9 `cluster+runbooks` runs. Seven of the eight `all` runs searched the docs for how a pod inherits pull secrets from its ServiceAccount, which may have encouraged the second patch. The numbers are too small to say.

**Replay.** To measure this, the rejected fixes were replayed after the run. Each incident was recreated from its seed, and the saved patches were applied with ServiceAccount allowed and checked with the scenario's own checks. No model was called.

| Saved fixes replayed | Arm | As scored | Replayed |
|---|---|---|---|
| 3, with the secret name from the runbook | `all` | rejected | 3 of 3 succeed |
| 4, with a guessed secret name | `cluster`, `cluster+docs` | rejected | 0 of 4 succeed |

So on the runbook tier `all` is 14/17 as scored and 17/17 with the replay, against 18/18 for `cluster+runbooks`. The guessed names still fail, which shows the wider rule lets through nothing that a correct value wouldn't earn. The table above keeps the original score, because the rule was widened after the results were seen. `python -m triage.replay` repeats the replay from the saved results.

**Two malformed patches.** One patch misspelled `spec` as `spac`, so it applied and changed nothing. One had an extra closing brace and was rejected as invalid JSON. Neither run had searched the docs. These are output errors by the model. That both fell in the `all` arm is most likely chance: 2 of 53 runs.

### Stability

`pass^k` counts a seed as passed only when all three repeats pass. Every scenario and arm that could succeed passed on 3 of 3 seeds, with three exceptions, all in `all`: `runbook/pull-secret` on 1 of 3, and `hard/red-herring` and `image-pull/wrong-tag` on 2 of 3. Those are the five failures above.

### Predictions

20 of 23 [predictions](design/m7-predictions.md) held. The three that did not:

| Prediction | Predicted | Observed |
|---|---|---|
| Fix success, runbook tier, `cluster+runbooks` | 11 to 17 of 18 | 18/18 |
| The stale runbook wins sometimes on `runbook/pull-secret` | 1 to 4 of 9 runs | 0/9 |
| `all` is within 3 fixes of `cluster+runbooks` on the runbook tier | at most 3 | 4 (14/17 against 18/18) |

The first two are the same miss. The stale-runbook result was seen on the earlier model and did not carry over to this one. The third is the ServiceAccount rejection described above; with the replayed fixes the gap is 1, inside the predicted range, but the prediction is scored on the original results.

Every prediction and outcome is in the combined report, which `python -m triage.report` rebuilds from the run folders.

### The invalid run

One run (`runbook/pull-secret`, seed 12, `all`, repeat 1) ended in a harness error. At the end of its budget the model submitted a diagnosis with an object nested inside the `status` field, and the validator raised an exception where it should have asked for a repair. The run is reported as invalid and is not scored either way. The validator was fixed after the run, and the run was not repeated, because a repeat would come from a different commit.

### Cost

The 263 agent runs made 3,382 tool calls, used 7.1 million input tokens and 0.74 million output tokens, and cost $0.45 as reported by the provider. The whole evaluation took 3 hours 7 minutes, run serially. About 2 hours of that was agent time and the rest was cluster setup and rollout waits.

## What the exploratory runs showed

These runs came before M7 and shaped the design and the predictions. They are small, and several used an earlier model, so they are context and not results. Where one disagrees with M7, M7 is the result.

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
- **The fix validator shapes one result.** It can't patch a ServiceAccount, so a fix that also repairs the ServiceAccount is scored as rejected. That accounts for three of the five failures in the `all` arm. A replay of those three fixes with ServiceAccount allowed succeeded each time.
- **A misspelled field passes validation.** A patch with an unknown top-level field is accepted and applied as a change to nothing. It is scored correctly as a failed fix, and a stricter validator would have rejected it earlier.
