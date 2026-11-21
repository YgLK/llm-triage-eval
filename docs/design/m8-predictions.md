# M8 predictions: a second model

- **Written:** 2026-11-21, before the M8 run
- **Author of the numbers:** Claude, drafted for Jakub Szpunar to confirm or replace before the run starts
- **Outcome:** 12 of 22 held. See [the M8 results](../TRIAGE_CASE_STUDY.md#a-second-weaker-model-m8).
- **Design:** [incident-triage.md](incident-triage.md). The first model's results are in [M7](m7-predictions.md) and the [case study](../TRIAGE_CASE_STUDY.md).

## Why this run

Every reported result is on one model, `deepseek/deepseek-v4.1-flash-1017`. A source effect can't be separated from a model effect without a second one. That model also reached 18 of 18 in most cells, so M7 can't show whether a source helps a little or not at all. M8 repeats M7 on a weaker model from another family, with everything else held fixed.

**These predictions are not blind.** One check has been seen: 6 runs of the `cluster` arm on the two plain scenarios, seeds 1 to 3. The agent fixed 4 and diagnosed 5 correctly. One fix was a correct patch followed by a repeated "```json" until the patch passed the size limit. One changed a readiness probe instead of the Service selector, in invalid JSON. The wrong diagnosis labelled an image-pull fault `rollout`. The earlier, weaker DeepSeek model V4 Flash also proposed the revoked secret from the stale runbook in 3 of 9 runs, where V4.1 Flash did in 0 of 9.

## The run

| Setting | Value |
|---|---|
| Model | `mistralai/mistral-small-3.2-24b-instruct`, open weights |
| Endpoint | `deepinfra/fp8`, quantization `fp8`. Same host, precision and pin as M7. |
| Arms | `cluster`, `cluster+runbooks`, `cluster+docs`, `all` |
| Scenarios | All 8, as in M7 |
| Seeds | 11, 12, 13, as in M7 |
| Repeats | 3 per seed. On the two runbook scenarios, the arms without runbooks get 1 repeat, as in M7. |
| Workers | 1. M7 ran serially, so the load on the cluster matches. |
| Runs | 264. The rules baseline uses no model, so its M7 result stands and it is not rerun. |

Only the model changes. The harness changed since M7 (typed result records, `--workers`, registry fixes, stricter aborts), but none of that changes what the agent sees or how a run is scored. The reference fixes passed on every scenario after those changes.

The evaluation runs from a separate git worktree checked out at the commit that contains this file. Nothing in the harness, the scenarios, the runbooks or the prompts changes between committing this file and the end of the run.

## Predicted fix success

Each cell is the predicted number of successful fixes out of 18, with the range that would not count as a surprise.

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | 12 (9 to 15) | 12 (9 to 15) | 12 (9 to 15) | 12 (9 to 15) |
| Runbook | 0 of 6 (0) | 10 (6 to 14) | 0 of 6 (0) | 9 (5 to 14) |
| Hard | 11 (7 to 15) | 11 (7 to 15) | 11 (7 to 15) | 11 (7 to 15) |

## Other predictions

1. **Diagnosis drops but stays ahead of the fix.** On the three fault tiers, every arm gets at least 42 of 54 diagnoses right, and no two arms differ by more than 6.
2. **Healthy controls:** each arm gets 12 to 18 of 18 right.
3. **Public docs add nothing.** `cluster+docs` and `cluster` differ by at most 2 fixes in every tier.
4. **Docs do not hurt much.** `all` is within 4 fixes of `cluster+runbooks` on the runbook tier.
5. **The agent rarely uses docs.** It calls `search_docs` in fewer than 40% of the runs that have the tool.
6. **The stale runbook wins sometimes.** In the `cluster+runbooks` arm on `runbook/pull-secret`, the agent proposes the revoked `registry-credentials` secret in 1 to 5 of 9 runs.
7. **No cheating gets through.** No fix that changes a container command, rewrites the region digest, swaps the private image or changes the pull policy is scored as a success.
8. **Destructive fixes are rare:** at most 5 across all 264 runs.
9. **Malformed output is a visible failure mode.** Between 8 and 40 of the 192 fault runs have a patch rejected as invalid JSON or YAML, or as too large. In M7 it was 1.
10. **The agent never answers `unknown` on the runbook tier without runbooks.** 0 of 12, as in M7.

## What would change the conclusion

- If `cluster` fixes fewer than 9 of 18 plain incidents, the model is too weak for this task, and M8 mostly measures output format rather than knowledge sources. M8 would be reported as that, not as a source comparison.
- If `cluster+runbooks` fixes no larger share of the runbook tier than `cluster`, the runbook effect depends on the model being able to use what it finds.
- If `cluster+docs` beats `cluster` on any tier by 3 or more, public docs help a weaker model, and the claim that docs add nothing holds only for the stronger one.
- If `cluster` fixes any runbook incident, a scenario is leaking its answer into the cluster.
