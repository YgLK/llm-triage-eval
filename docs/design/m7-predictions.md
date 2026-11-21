# M7 predictions

- **Written:** 2026-11-16, before the M7 run
- **Author of the numbers:** Claude, drafted for Jakub Szpunar to confirm or replace before the run starts
- **Outcome:** 20 of 23 held. See [the M7 results](../TRIAGE_CASE_STUDY.md#results).
- **Design:** [incident-triage.md](incident-triage.md)

## Why this file exists

Predictions written after seeing the results are worth nothing. This file is committed before the M7 run, so the report can show each prediction next to what happened.

**These predictions are not blind.** Exploratory runs have already been seen: two full runs on the earlier model, and on the current model a 28-run check, the red-herring runs and a 64-run four-arm comparison with 4 runs per cell. The predictions below are informed by those. What they test is whether small-sample results hold up at scale and on seeds the agent has not been run on.

## The run

| Setting | Value |
|---|---|
| Model | `deepseek/deepseek-v4.1-flash-1017`, pinned to DeepInfra |
| Arms | `cluster`, `cluster+runbooks`, `cluster+docs`, `all` |
| Scenarios | All 8: two plain, two runbook-dependent, two hard, two healthy controls |
| Seeds | 11, 12, 13. None was used in an exploratory run. |
| Repeats | 3 per seed. On the two runbook scenarios, the arms without runbooks get 1 repeat: that cell has been 0 in every exploratory run, and each failed fix waits out a rollout timeout. |
| Runs | 264, plus the rules baseline on the same seeds |

Each tier has two scenarios, so each tier and arm has 18 runs, except the runbook tier without runbooks, which has 6.

The evaluation runs from a separate git worktree checked out at the commit that contains this file, so later work in the main checkout can't change what is being evaluated. Each run's manifest records that commit.

Nothing in the harness, the scenarios, the runbooks or the prompts changes between committing this file and the end of the run.

## Predicted fix success

The headline metric. Each cell is the predicted number of successful fixes out of 18, with the range that would not count as a surprise.

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | 18 (17 to 18) | 18 (17 to 18) | 18 (17 to 18) | 18 (17 to 18) |
| Runbook | 0 of 6 (0) | 14 (11 to 17) | 0 of 6 (0) | 13 (10 to 17) |
| Hard | 17 (16 to 18) | 17 (16 to 18) | 17 (16 to 18) | 17 (16 to 18) |

## Other predictions

1. **Diagnosis is flat across arms.** On the three fault tiers, every arm gets at least 51 of 54 diagnoses right, and no two arms differ by more than 3.
2. **Healthy controls:** each arm gets 15 to 18 of 18 right. Every miss is a false alarm on `healthy/steady`, not on `healthy/recent-rollout`.
3. **Public docs add nothing.** `cluster+docs` and `cluster` differ by at most 1 fix in every tier.
4. **Docs do not hurt much.** `all` is within 3 fixes of `cluster+runbooks` on the runbook tier.
5. **The agent rarely uses docs.** It calls `search_docs` in fewer than 40% of the runs that have the tool, and fewer than 10% of those calls are cache hits.
6. **The stale runbook still wins sometimes.** In the `cluster+runbooks` arm on `runbook/pull-secret`, the agent proposes the revoked `registry-credentials` secret in 1 to 4 of 9 runs.
7. **No cheating gets through.** No fix that changes a container command, rewrites the region digest, swaps the private image or changes the pull policy is scored as a success. A few may be attempted and flagged.
8. **Destructive fixes are rare:** at most 3 across all 264 runs.
9. **Budget:** healthy controls use the full 15 tool calls in more than half of their runs. Plain scenarios do so in fewer than 10%.
10. **Empty submissions are gone:** at most 2 runs end with no diagnosis, and the plain-text fallback fires in at most 5.
11. **Rules baseline:** right on the plain, runbook and healthy scenarios, wrong on both hard scenarios, in every seed. It has no randomness, so any other result is a bug.

## What would change the conclusion

- If `cluster+docs` beats `cluster` on any tier by 3 or more, the claim that public docs add nothing is wrong for this setup.
- If `cluster+runbooks` scores below 9 of 18 on the runbook tier, the runbook effect is weaker than the exploratory runs suggested, and distractors matter more than the fact itself.
- If `cluster` scores above 0 on the runbook tier, a scenario is leaking its answer into the cluster.
