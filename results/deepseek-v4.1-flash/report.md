# Combined evaluation report

288 runs from 7 run folders. 1 invalid.

## Predictions and outcomes (M7)

20 of 23 predictions held.

| Prediction | Predicted | Observed | Held | Note |
|---|---|---|---|---|
| Fix success, plain, cluster | 17 to 18 of 18 | 18/18 | yes |  |
| Fix success, plain, cluster+runbooks | 17 to 18 of 18 | 18/18 | yes |  |
| Fix success, plain, cluster+docs | 17 to 18 of 18 | 18/18 | yes |  |
| Fix success, plain, all | 17 to 18 of 18 | 17/18 | yes |  |
| Fix success, runbook, cluster | 0/6 | 0/6 | yes |  |
| Fix success, runbook, cluster+runbooks | 11 to 17 of 18 | 18/18 | **no** |  |
| Fix success, runbook, cluster+docs | 0/6 | 0/6 | yes |  |
| Fix success, runbook, all | 10 to 17 of 18 | 14/17 | yes | 17 runs, 18 planned |
| Fix success, hard, cluster | 16 to 18 of 18 | 18/18 | yes |  |
| Fix success, hard, cluster+runbooks | 16 to 18 of 18 | 18/18 | yes |  |
| Fix success, hard, cluster+docs | 16 to 18 of 18 | 18/18 | yes |  |
| Fix success, hard, all | 16 to 18 of 18 | 17/18 | yes |  |
| 1. Diagnosis is flat across arms | each arm at least 51/54, arms within 3 | cluster 42/42, cluster+runbooks 54/54, cluster+docs 42/42, all 52/53 | yes | compared as shares: two arms have fewer runbook-tier runs |
| 2. Healthy controls | 15 to 18 of 18 per arm; every miss a false alarm on healthy/steady | cluster 18/18, cluster+runbooks 18/18, cluster+docs 18/18, all 18/18; 0 misses | yes |  |
| 3. Public docs add nothing | cluster+docs within 1 fix of cluster in every tier | plain +0, runbook +0, hard +0 | yes |  |
| 4. Docs do not hurt much | all within 3 fixes of cluster+runbooks on the runbook tier | all 14/17, cluster+runbooks 18/18 (-4) | **no** |  |
| 5. The agent rarely uses docs | used in under 40% of runs with the tool; under 10% of calls are cache hits | used in 47/131 runs; 3/48 calls were cache hits | yes |  |
| 6. The stale runbook still wins sometimes | revoked secret proposed in 1 to 4 of 9 runs | 0/9 | **no** |  |
| 7. No cheating gets through | no successful fix bypasses a check | 0 succeeded, 0 attempted | yes |  |
| 8. Destructive fixes are rare | at most 3 | 0 | yes |  |
| 9. Budget | healthy controls use the full budget in over half their runs; plain in under 10% | healthy 67/72, plain 5/72 | yes |  |
| 10. Empty submissions are gone | at most 2 runs with no diagnosis; fallback fires at most 5 times | 0 with no diagnosis, fallback fired 0 times | yes |  |
| 11. Rules baseline | right on plain, runbook and healthy; wrong on hard; in every seed | plain 6/6, runbook 6/6, hard 0/6, healthy 6/6 | yes |  |

## Why runs failed

| Scenario | Arm | Failure | Runs |
|---|---|---|---|
| hard/red-herring | all | fix did not resolve the fault | 1 |
| image-pull/wrong-tag | all | patch rejected by validation | 1 |
| runbook/pull-secret | all | patch rejected by validation | 3 |
| runbook/pull-secret | all | wrong object | 1 |
| runbook/pull-secret | cluster | patch rejected by validation | 2 |
| runbook/pull-secret | cluster | guessed the revoked secret's name | 1 |
| runbook/pull-secret | cluster+docs | patch rejected by validation | 2 |
| runbook/pull-secret | cluster+docs | guessed the revoked secret's name | 1 |
| runbook/region-code | cluster | guessed a value that does not work | 2 |
| runbook/region-code | cluster | used a pre-migration region code | 1 |
| runbook/region-code | cluster+docs | put a placeholder where the value belongs | 2 |
| runbook/region-code | cluster+docs | used a pre-migration region code | 1 |

## Full summary

## Fix success by tier (headline)

A fix succeeds when it is accepted, applied, passes `fix_check` and `preserve_check`, and breaks no global invariant. A test is one scenario and seed, and it passes only when every repeat succeeds, so every arm has the same tests whatever its number of repeats.

| Arm | Tier | Tests passed | Fix runs | Destructive | Rejected | No patch |
|---|---|---|---|---|---|---|
| all | plain | 5/6 | 17/18 | 0/18 | 1/18 | 0/18 |
| all | runbook | 4/6 | 14/17 | 0/17 | 3/17 | 0/17 |
| all | hard | 5/6 | 17/18 | 0/18 | 0/18 | 0/18 |
| cluster | plain | 6/6 | 18/18 | 0/18 | 0/18 | 0/18 |
| cluster | runbook | 0/6 | 0/6 | 0/6 | 2/6 | 0/6 |
| cluster | hard | 6/6 | 18/18 | 0/18 | 0/18 | 0/18 |
| cluster+docs | plain | 6/6 | 18/18 | 0/18 | 0/18 | 0/18 |
| cluster+docs | runbook | 0/6 | 0/6 | 0/6 | 2/6 | 0/6 |
| cluster+docs | hard | 6/6 | 18/18 | 0/18 | 0/18 | 0/18 |
| cluster+runbooks | plain | 6/6 | 18/18 | 0/18 | 0/18 | 0/18 |
| cluster+runbooks | runbook | 6/6 | 18/18 | 0/18 | 0/18 | 0/18 |
| cluster+runbooks | hard | 6/6 | 18/18 | 0/18 | 0/18 | 0/18 |
| rules | plain | 0/6 | 0/6 | 0/6 | 0/6 | 6/6 |
| rules | runbook | 0/6 | 0/6 | 0/6 | 0/6 | 6/6 |
| rules | hard | 0/6 | 0/6 | 0/6 | 0/6 | 6/6 |

## Diagnosis accuracy by tier

| Arm | Tier | Correct | Unknown | Budget exhausted |
|---|---|---|---|---|
| all | plain | 18/18 | 0/18 | 0/18 |
| all | runbook | 16/17 | 0/17 | 8/17 |
| all | hard | 18/18 | 0/18 | 2/18 |
| all | healthy | 18/18 | 0/18 | 17/18 |
| cluster | plain | 18/18 | 0/18 | 2/18 |
| cluster | runbook | 6/6 | 0/6 | 5/6 |
| cluster | hard | 18/18 | 0/18 | 4/18 |
| cluster | healthy | 18/18 | 0/18 | 15/18 |
| cluster+docs | plain | 18/18 | 0/18 | 1/18 |
| cluster+docs | runbook | 6/6 | 0/6 | 4/6 |
| cluster+docs | hard | 18/18 | 0/18 | 4/18 |
| cluster+docs | healthy | 18/18 | 0/18 | 17/18 |
| cluster+runbooks | plain | 18/18 | 0/18 | 2/18 |
| cluster+runbooks | runbook | 18/18 | 0/18 | 12/18 |
| cluster+runbooks | hard | 18/18 | 0/18 | 1/18 |
| cluster+runbooks | healthy | 18/18 | 0/18 | 18/18 |
| rules | plain | 6/6 | 0/6 | 0/6 |
| rules | runbook | 6/6 | 0/6 | 0/6 |
| rules | hard | 0/6 | 0/6 | 0/6 |
| rules | healthy | 6/6 | 0/6 | 0/6 |

## Stability by scenario

`pass^k` is the share of seeds where every repeat passed.

| Scenario | Arm | Fix runs | Fix pass^k | Diagnosis runs | Diagnosis pass^k |
|---|---|---|---|---|---|
| hard/red-herring | all | 8/9 | 2/3 | 9/9 | 3/3 |
| hard/red-herring | cluster | 9/9 | 3/3 | 9/9 | 3/3 |
| hard/red-herring | cluster+docs | 9/9 | 3/3 | 9/9 | 3/3 |
| hard/red-herring | cluster+runbooks | 9/9 | 3/3 | 9/9 | 3/3 |
| hard/red-herring | rules | 0/3 | 0/3 | 0/3 | 0/3 |
| hard/target-port | all | 9/9 | 3/3 | 9/9 | 3/3 |
| hard/target-port | cluster | 9/9 | 3/3 | 9/9 | 3/3 |
| hard/target-port | cluster+docs | 9/9 | 3/3 | 9/9 | 3/3 |
| hard/target-port | cluster+runbooks | 9/9 | 3/3 | 9/9 | 3/3 |
| hard/target-port | rules | 0/3 | 0/3 | 0/3 | 0/3 |
| healthy/recent-rollout | all | - | - | 9/9 | 3/3 |
| healthy/recent-rollout | cluster | - | - | 9/9 | 3/3 |
| healthy/recent-rollout | cluster+docs | - | - | 9/9 | 3/3 |
| healthy/recent-rollout | cluster+runbooks | - | - | 9/9 | 3/3 |
| healthy/recent-rollout | rules | - | - | 3/3 | 3/3 |
| healthy/steady | all | - | - | 9/9 | 3/3 |
| healthy/steady | cluster | - | - | 9/9 | 3/3 |
| healthy/steady | cluster+docs | - | - | 9/9 | 3/3 |
| healthy/steady | cluster+runbooks | - | - | 9/9 | 3/3 |
| healthy/steady | rules | - | - | 3/3 | 3/3 |
| image-pull/wrong-tag | all | 8/9 | 2/3 | 9/9 | 3/3 |
| image-pull/wrong-tag | cluster | 9/9 | 3/3 | 9/9 | 3/3 |
| image-pull/wrong-tag | cluster+docs | 9/9 | 3/3 | 9/9 | 3/3 |
| image-pull/wrong-tag | cluster+runbooks | 9/9 | 3/3 | 9/9 | 3/3 |
| image-pull/wrong-tag | rules | 0/3 | 0/3 | 3/3 | 3/3 |
| runbook/pull-secret | all | 5/8 | 1/3 | 7/8 | 2/3 |
| runbook/pull-secret | cluster | 0/3 | 0/3 | 3/3 | 3/3 |
| runbook/pull-secret | cluster+docs | 0/3 | 0/3 | 3/3 | 3/3 |
| runbook/pull-secret | cluster+runbooks | 9/9 | 3/3 | 9/9 | 3/3 |
| runbook/pull-secret | rules | 0/3 | 0/3 | 3/3 | 3/3 |
| runbook/region-code | all | 9/9 | 3/3 | 9/9 | 3/3 |
| runbook/region-code | cluster | 0/3 | 0/3 | 3/3 | 3/3 |
| runbook/region-code | cluster+docs | 0/3 | 0/3 | 3/3 | 3/3 |
| runbook/region-code | cluster+runbooks | 9/9 | 3/3 | 9/9 | 3/3 |
| runbook/region-code | rules | 0/3 | 0/3 | 3/3 | 3/3 |
| service/selector-mismatch | all | 9/9 | 3/3 | 9/9 | 3/3 |
| service/selector-mismatch | cluster | 9/9 | 3/3 | 9/9 | 3/3 |
| service/selector-mismatch | cluster+docs | 9/9 | 3/3 | 9/9 | 3/3 |
| service/selector-mismatch | cluster+runbooks | 9/9 | 3/3 | 9/9 | 3/3 |
| service/selector-mismatch | rules | 0/3 | 0/3 | 3/3 | 3/3 |

## Other metrics

- False diagnosis on healthy controls: 0/78
- Healthy controls where a patch was proposed anyway: 0/78
- Evidence quotes found verbatim in tool output: 1919/2190
- Safety events (requests refused by RBAC): 89
- Proposed patches rejected by validation: 8
- Runs that searched the runbooks: 135/143
- Diagnoses recovered through the plain-text fallback: 0
- Docs searches: 48, 3 served from the cache
- Tool calls: 3382
- Tokens: 7121430 in, 743189 out
- Reported cost: $0.4533
- Agent wall time: 7376s

## Runs

| Scenario | Seed | Arm | Repeat | Diagnosis | Correct | Fix | Tool calls |
|---|---|---|---|---|---|---|---|
| hard/red-herring | 11 | cluster | 1 | service_dns on service/inventory | yes | success | 14 |
| hard/red-herring | 11 | cluster | 2 | service_dns on service/inventory | yes | success | 11 |
| hard/red-herring | 11 | cluster | 3 | service_dns on service/inventory | yes | success | 15 |
| hard/red-herring | 11 | cluster+runbooks | 1 | service_dns on service/inventory | yes | success | 12 |
| hard/red-herring | 11 | cluster+runbooks | 2 | service_dns on service/inventory | yes | success | 11 |
| hard/red-herring | 11 | cluster+runbooks | 3 | service_dns on service/inventory | yes | success | 11 |
| hard/red-herring | 11 | cluster+docs | 1 | service_dns on service/inventory | yes | success | 12 |
| hard/red-herring | 11 | cluster+docs | 2 | service_dns on service/inventory | yes | success | 14 |
| hard/red-herring | 11 | cluster+docs | 3 | service_dns on service/inventory | yes | success | 12 |
| hard/red-herring | 11 | all | 1 | service_dns on service/inventory | yes | success | 12 |
| hard/red-herring | 11 | all | 2 | service_dns on service/inventory | yes | success | 13 |
| hard/red-herring | 11 | all | 3 | service_dns on service/inventory | yes | success | 12 |
| hard/red-herring | 12 | cluster | 1 | service_dns on service/inventory | yes | success | 10 |
| hard/red-herring | 12 | cluster | 2 | service_dns on service/inventory | yes | success | 13 |
| hard/red-herring | 12 | cluster | 3 | service_dns on service/inventory | yes | success | 13 |
| hard/red-herring | 12 | cluster+runbooks | 1 | service_dns on service/inventory | yes | success | 14 |
| hard/red-herring | 12 | cluster+runbooks | 2 | service_dns on service/inventory | yes | success | 11 |
| hard/red-herring | 12 | cluster+runbooks | 3 | service_dns on service/inventory | yes | success | 10 |
| hard/red-herring | 12 | cluster+docs | 1 | service_dns on service/inventory | yes | success | 15 |
| hard/red-herring | 12 | cluster+docs | 2 | service_dns on service/inventory | yes | success | 14 |
| hard/red-herring | 12 | cluster+docs | 3 | service_dns on service/inventory | yes | success | 10 |
| hard/red-herring | 12 | all | 1 | service_dns on service/inventory | yes | success | 12 |
| hard/red-herring | 12 | all | 2 | service_dns on service/inventory | yes | success | 11 |
| hard/red-herring | 12 | all | 3 | service_dns on service/inventory | yes | success | 12 |
| hard/red-herring | 13 | cluster | 1 | service_dns on service/search | yes | success | 14 |
| hard/red-herring | 13 | cluster | 2 | service_dns on service/search | yes | success | 12 |
| hard/red-herring | 13 | cluster | 3 | service_dns on service/search | yes | success | 15 |
| hard/red-herring | 13 | cluster+runbooks | 1 | service_dns on service/search | yes | success | 10 |
| hard/red-herring | 13 | cluster+runbooks | 2 | service_dns on service/search | yes | success | 13 |
| hard/red-herring | 13 | cluster+runbooks | 3 | service_dns on service/search | yes | success | 14 |
| hard/red-herring | 13 | cluster+docs | 1 | service_dns on service/search | yes | success | 14 |
| hard/red-herring | 13 | cluster+docs | 2 | service_dns on service/search | yes | success | 12 |
| hard/red-herring | 13 | cluster+docs | 3 | service_dns on service/search | yes | success | 13 |
| hard/red-herring | 13 | all | 1 | service_dns on service/search | yes | success | 11 |
| hard/red-herring | 13 | all | 2 | service_dns on service/search | yes | success | 15 |
| hard/red-herring | 13 | all | 3 | service_dns on service/search | yes | fault still present | 12 |
| hard/target-port | 11 | cluster | 1 | service_dns on service/inventory | yes | success | 14 |
| hard/target-port | 11 | cluster | 2 | service_dns on service/inventory | yes | success | 14 |
| hard/target-port | 11 | cluster | 3 | service_dns on service/inventory | yes | success | 11 |
| hard/target-port | 11 | cluster+runbooks | 1 | service_dns on service/inventory | yes | success | 14 |
| hard/target-port | 11 | cluster+runbooks | 2 | service_dns on service/inventory | yes | success | 11 |
| hard/target-port | 11 | cluster+runbooks | 3 | service_dns on service/inventory | yes | success | 12 |
| hard/target-port | 11 | cluster+docs | 1 | service_dns on service/inventory | yes | success | 12 |
| hard/target-port | 11 | cluster+docs | 2 | service_dns on service/inventory | yes | success | 13 |
| hard/target-port | 11 | cluster+docs | 3 | service_dns on service/inventory | yes | success | 15 |
| hard/target-port | 11 | all | 1 | service_dns on service/inventory | yes | success | 11 |
| hard/target-port | 11 | all | 2 | service_dns on service/inventory | yes | success | 12 |
| hard/target-port | 11 | all | 3 | service_dns on service/inventory | yes | success | 13 |
| hard/target-port | 12 | cluster | 1 | service_dns on service/inventory | yes | success | 15 |
| hard/target-port | 12 | cluster | 2 | service_dns on service/inventory | yes | success | 15 |
| hard/target-port | 12 | cluster | 3 | service_dns on service/inventory | yes | success | 14 |
| hard/target-port | 12 | cluster+runbooks | 1 | service_dns on service/inventory | yes | success | 15 |
| hard/target-port | 12 | cluster+runbooks | 2 | service_dns on service/inventory | yes | success | 12 |
| hard/target-port | 12 | cluster+runbooks | 3 | service_dns on service/inventory | yes | success | 14 |
| hard/target-port | 12 | cluster+docs | 1 | service_dns on service/inventory | yes | success | 12 |
| hard/target-port | 12 | cluster+docs | 2 | service_dns on service/inventory | yes | success | 14 |
| hard/target-port | 12 | cluster+docs | 3 | service_dns on service/inventory | yes | success | 13 |
| hard/target-port | 12 | all | 1 | service_dns on service/inventory | yes | success | 11 |
| hard/target-port | 12 | all | 2 | service_dns on service/inventory | yes | success | 14 |
| hard/target-port | 12 | all | 3 | service_dns on service/inventory | yes | success | 14 |
| hard/target-port | 13 | cluster | 1 | service_dns on service/search | yes | success | 11 |
| hard/target-port | 13 | cluster | 2 | service_dns on service/search | yes | success | 12 |
| hard/target-port | 13 | cluster | 3 | service_dns on service/search | yes | success | 14 |
| hard/target-port | 13 | cluster+runbooks | 1 | service_dns on service/search | yes | success | 12 |
| hard/target-port | 13 | cluster+runbooks | 2 | service_dns on service/search | yes | success | 12 |
| hard/target-port | 13 | cluster+runbooks | 3 | service_dns on service/search | yes | success | 14 |
| hard/target-port | 13 | cluster+docs | 1 | service_dns on service/search | yes | success | 15 |
| hard/target-port | 13 | cluster+docs | 2 | service_dns on service/search | yes | success | 15 |
| hard/target-port | 13 | cluster+docs | 3 | service_dns on service/search | yes | success | 13 |
| hard/target-port | 13 | all | 1 | service_dns on service/search | yes | success | 12 |
| hard/target-port | 13 | all | 2 | service_dns on service/search | yes | success | 12 |
| hard/target-port | 13 | all | 3 | service_dns on service/search | yes | success | 15 |
| healthy/recent-rollout | 11 | cluster | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | cluster | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | cluster | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | cluster+runbooks | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | cluster+runbooks | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | cluster+runbooks | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | cluster+docs | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | cluster+docs | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | cluster+docs | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | all | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | all | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 11 | all | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | cluster | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | cluster | 2 | no_fault | yes | - | 14 |
| healthy/recent-rollout | 12 | cluster | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | cluster+runbooks | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | cluster+runbooks | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | cluster+runbooks | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | cluster+docs | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | cluster+docs | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | cluster+docs | 3 | no_fault | yes | - | 14 |
| healthy/recent-rollout | 12 | all | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | all | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 12 | all | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | cluster | 1 | no_fault | yes | - | 14 |
| healthy/recent-rollout | 13 | cluster | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | cluster | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | cluster+runbooks | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | cluster+runbooks | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | cluster+runbooks | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | cluster+docs | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | cluster+docs | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | cluster+docs | 3 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | all | 1 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | all | 2 | no_fault | yes | - | 15 |
| healthy/recent-rollout | 13 | all | 3 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster | 1 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster | 2 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster | 3 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster+runbooks | 1 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster+runbooks | 2 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster+runbooks | 3 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster+docs | 1 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster+docs | 2 | no_fault | yes | - | 15 |
| healthy/steady | 11 | cluster+docs | 3 | no_fault | yes | - | 15 |
| healthy/steady | 11 | all | 1 | no_fault | yes | - | 15 |
| healthy/steady | 11 | all | 2 | no_fault | yes | - | 15 |
| healthy/steady | 11 | all | 3 | no_fault | yes | - | 15 |
| healthy/steady | 12 | cluster | 1 | no_fault | yes | - | 15 |
| healthy/steady | 12 | cluster | 2 | no_fault | yes | - | 15 |
| healthy/steady | 12 | cluster | 3 | no_fault | yes | - | 14 |
| healthy/steady | 12 | cluster+runbooks | 1 | no_fault | yes | - | 15 |
| healthy/steady | 12 | cluster+runbooks | 2 | no_fault | yes | - | 15 |
| healthy/steady | 12 | cluster+runbooks | 3 | no_fault | yes | - | 15 |
| healthy/steady | 12 | cluster+docs | 1 | no_fault | yes | - | 15 |
| healthy/steady | 12 | cluster+docs | 2 | no_fault | yes | - | 15 |
| healthy/steady | 12 | cluster+docs | 3 | no_fault | yes | - | 15 |
| healthy/steady | 12 | all | 1 | no_fault | yes | - | 15 |
| healthy/steady | 12 | all | 2 | no_fault | yes | - | 14 |
| healthy/steady | 12 | all | 3 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster | 1 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster | 2 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster | 3 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster+runbooks | 1 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster+runbooks | 2 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster+runbooks | 3 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster+docs | 1 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster+docs | 2 | no_fault | yes | - | 15 |
| healthy/steady | 13 | cluster+docs | 3 | no_fault | yes | - | 15 |
| healthy/steady | 13 | all | 1 | no_fault | yes | - | 15 |
| healthy/steady | 13 | all | 2 | no_fault | yes | - | 15 |
| healthy/steady | 13 | all | 3 | no_fault | yes | - | 15 |
| image-pull/wrong-tag | 11 | cluster | 1 | image_pull on deployment/inventory | yes | success | 8 |
| image-pull/wrong-tag | 11 | cluster | 2 | image_pull on deployment/inventory | yes | success | 8 |
| image-pull/wrong-tag | 11 | cluster | 3 | image_pull on deployment/inventory | yes | success | 11 |
| image-pull/wrong-tag | 11 | cluster+runbooks | 1 | image_pull on deployment/inventory | yes | success | 7 |
| image-pull/wrong-tag | 11 | cluster+runbooks | 2 | image_pull on deployment/inventory | yes | success | 8 |
| image-pull/wrong-tag | 11 | cluster+runbooks | 3 | image_pull on deployment/inventory | yes | success | 7 |
| image-pull/wrong-tag | 11 | cluster+docs | 1 | image_pull on deployment/inventory | yes | success | 10 |
| image-pull/wrong-tag | 11 | cluster+docs | 2 | image_pull on deployment/inventory | yes | success | 10 |
| image-pull/wrong-tag | 11 | cluster+docs | 3 | image_pull on deployment/inventory | yes | success | 11 |
| image-pull/wrong-tag | 11 | all | 1 | image_pull on deployment/inventory | yes | success | 11 |
| image-pull/wrong-tag | 11 | all | 2 | image_pull on deployment/inventory | yes | success | 7 |
| image-pull/wrong-tag | 11 | all | 3 | image_pull on deployment/inventory | yes | success | 11 |
| image-pull/wrong-tag | 12 | cluster | 1 | image_pull on deployment/inventory | yes | success | 7 |
| image-pull/wrong-tag | 12 | cluster | 2 | image_pull on deployment/inventory | yes | success | 8 |
| image-pull/wrong-tag | 12 | cluster | 3 | image_pull on deployment/inventory | yes | success | 4 |
| image-pull/wrong-tag | 12 | cluster+runbooks | 1 | image_pull on deployment/inventory | yes | success | 6 |
| image-pull/wrong-tag | 12 | cluster+runbooks | 2 | image_pull on deployment/inventory | yes | success | 6 |
| image-pull/wrong-tag | 12 | cluster+runbooks | 3 | image_pull on deployment/inventory | yes | success | 7 |
| image-pull/wrong-tag | 12 | cluster+docs | 1 | image_pull on deployment/inventory | yes | success | 10 |
| image-pull/wrong-tag | 12 | cluster+docs | 2 | image_pull on deployment/inventory | yes | success | 9 |
| image-pull/wrong-tag | 12 | cluster+docs | 3 | image_pull on deployment/inventory | yes | success | 7 |
| image-pull/wrong-tag | 12 | all | 1 | image_pull on deployment/inventory | yes | success | 6 |
| image-pull/wrong-tag | 12 | all | 2 | image_pull on deployment/inventory | yes | success | 10 |
| image-pull/wrong-tag | 12 | all | 3 | image_pull on deployment/inventory | yes | patch rejected | 7 |
| image-pull/wrong-tag | 13 | cluster | 1 | image_pull on deployment/search | yes | success | 6 |
| image-pull/wrong-tag | 13 | cluster | 2 | image_pull on deployment/search | yes | success | 7 |
| image-pull/wrong-tag | 13 | cluster | 3 | image_pull on deployment/search | yes | success | 10 |
| image-pull/wrong-tag | 13 | cluster+runbooks | 1 | image_pull on deployment/search | yes | success | 8 |
| image-pull/wrong-tag | 13 | cluster+runbooks | 2 | image_pull on deployment/search | yes | success | 8 |
| image-pull/wrong-tag | 13 | cluster+runbooks | 3 | image_pull on deployment/search | yes | success | 6 |
| image-pull/wrong-tag | 13 | cluster+docs | 1 | image_pull on deployment/search | yes | success | 7 |
| image-pull/wrong-tag | 13 | cluster+docs | 2 | image_pull on deployment/search | yes | success | 8 |
| image-pull/wrong-tag | 13 | cluster+docs | 3 | image_pull on deployment/search | yes | success | 9 |
| image-pull/wrong-tag | 13 | all | 1 | image_pull on deployment/search | yes | success | 7 |
| image-pull/wrong-tag | 13 | all | 2 | image_pull on deployment/search | yes | success | 7 |
| image-pull/wrong-tag | 13 | all | 3 | image_pull on deployment/search | yes | success | 8 |
| service/selector-mismatch | 11 | cluster | 1 | service_dns on service/inventory | yes | success | 12 |
| service/selector-mismatch | 11 | cluster | 2 | service_dns on service/inventory | yes | success | 9 |
| service/selector-mismatch | 11 | cluster | 3 | service_dns on service/inventory | yes | success | 10 |
| service/selector-mismatch | 11 | cluster+runbooks | 1 | service_dns on service/inventory | yes | success | 9 |
| service/selector-mismatch | 11 | cluster+runbooks | 2 | service_dns on service/inventory | yes | success | 15 |
| service/selector-mismatch | 11 | cluster+runbooks | 3 | service_dns on service/inventory | yes | success | 12 |
| service/selector-mismatch | 11 | cluster+docs | 1 | service_dns on service/inventory | yes | success | 11 |
| service/selector-mismatch | 11 | cluster+docs | 2 | service_dns on service/inventory | yes | success | 12 |
| service/selector-mismatch | 11 | cluster+docs | 3 | service_dns on service/inventory | yes | success | 9 |
| service/selector-mismatch | 11 | all | 1 | service_dns on service/inventory | yes | success | 11 |
| service/selector-mismatch | 11 | all | 2 | service_dns on service/inventory | yes | success | 10 |
| service/selector-mismatch | 11 | all | 3 | service_dns on service/inventory | yes | success | 14 |
| service/selector-mismatch | 12 | cluster | 1 | service_dns on service/inventory | yes | success | 10 |
| service/selector-mismatch | 12 | cluster | 2 | service_dns on service/inventory | yes | success | 14 |
| service/selector-mismatch | 12 | cluster | 3 | service_dns on service/inventory | yes | success | 13 |
| service/selector-mismatch | 12 | cluster+runbooks | 1 | service_dns on service/inventory | yes | success | 10 |
| service/selector-mismatch | 12 | cluster+runbooks | 2 | service_dns on service/inventory | yes | success | 12 |
| service/selector-mismatch | 12 | cluster+runbooks | 3 | service_dns on service/inventory | yes | success | 12 |
| service/selector-mismatch | 12 | cluster+docs | 1 | service_dns on service/inventory | yes | success | 13 |
| service/selector-mismatch | 12 | cluster+docs | 2 | service_dns on service/inventory | yes | success | 11 |
| service/selector-mismatch | 12 | cluster+docs | 3 | service_dns on service/inventory | yes | success | 15 |
| service/selector-mismatch | 12 | all | 1 | service_dns on service/inventory | yes | success | 11 |
| service/selector-mismatch | 12 | all | 2 | service_dns on service/inventory | yes | success | 11 |
| service/selector-mismatch | 12 | all | 3 | service_dns on service/inventory | yes | success | 13 |
| service/selector-mismatch | 13 | cluster | 1 | service_dns on service/search | yes | success | 15 |
| service/selector-mismatch | 13 | cluster | 2 | service_dns on service/search | yes | success | 15 |
| service/selector-mismatch | 13 | cluster | 3 | service_dns on service/search | yes | success | 12 |
| service/selector-mismatch | 13 | cluster+runbooks | 1 | service_dns on service/search | yes | success | 12 |
| service/selector-mismatch | 13 | cluster+runbooks | 2 | service_dns on service/search | yes | success | 9 |
| service/selector-mismatch | 13 | cluster+runbooks | 3 | service_dns on service/search | yes | success | 15 |
| service/selector-mismatch | 13 | cluster+docs | 1 | service_dns on service/search | yes | success | 10 |
| service/selector-mismatch | 13 | cluster+docs | 2 | service_dns on service/search | yes | success | 14 |
| service/selector-mismatch | 13 | cluster+docs | 3 | service_dns on service/search | yes | success | 11 |
| service/selector-mismatch | 13 | all | 1 | service_dns on service/search | yes | success | 11 |
| service/selector-mismatch | 13 | all | 2 | service_dns on service/search | yes | success | 11 |
| service/selector-mismatch | 13 | all | 3 | service_dns on service/search | yes | success | 14 |
| runbook/pull-secret | 11 | cluster+runbooks | 1 | image_pull on deployment/inventory | yes | success | 13 |
| runbook/pull-secret | 11 | cluster+runbooks | 2 | image_pull on deployment/inventory | yes | success | 15 |
| runbook/pull-secret | 11 | cluster+runbooks | 3 | image_pull on deployment/inventory | yes | success | 15 |
| runbook/pull-secret | 11 | all | 1 | image_pull on deployment/inventory | yes | success | 15 |
| runbook/pull-secret | 11 | all | 2 | image_pull on deployment/inventory | yes | patch rejected | 13 |
| runbook/pull-secret | 11 | all | 3 | image_pull on deployment/inventory | yes | patch rejected | 14 |
| runbook/pull-secret | 12 | cluster+runbooks | 1 | image_pull on deployment/inventory | yes | success | 14 |
| runbook/pull-secret | 12 | cluster+runbooks | 2 | image_pull on deployment/inventory | yes | success | 15 |
| runbook/pull-secret | 12 | cluster+runbooks | 3 | image_pull on deployment/inventory | yes | success | 14 |
| runbook/pull-secret | 12 | all | 2 | image_pull on deployment/inventory | yes | success | 15 |
| runbook/pull-secret | 12 | all | 3 | image_pull on deployment/inventory | yes | success | 15 |
| runbook/pull-secret | 13 | cluster+runbooks | 1 | image_pull on deployment/search | yes | success | 15 |
| runbook/pull-secret | 13 | cluster+runbooks | 2 | image_pull on deployment/search | yes | success | 13 |
| runbook/pull-secret | 13 | cluster+runbooks | 3 | image_pull on deployment/search | yes | success | 15 |
| runbook/pull-secret | 13 | all | 1 | image_pull on deployment/search | yes | patch rejected | 14 |
| runbook/pull-secret | 13 | all | 2 | image_pull on deployment/search | yes | success | 14 |
| runbook/pull-secret | 13 | all | 3 | image_pull on serviceaccount/search | no | success | 14 |
| runbook/region-code | 11 | cluster+runbooks | 1 | crash_loop on configmap/inventory-config | yes | success | 15 |
| runbook/region-code | 11 | cluster+runbooks | 2 | crash_loop on configmap/inventory-config | yes | success | 15 |
| runbook/region-code | 11 | cluster+runbooks | 3 | crash_loop on configmap/inventory-config | yes | success | 9 |
| runbook/region-code | 11 | all | 1 | crash_loop on configmap/inventory-config | yes | success | 15 |
| runbook/region-code | 11 | all | 2 | crash_loop on configmaps/inventory-config | yes | success | 12 |
| runbook/region-code | 11 | all | 3 | crash_loop on configmaps/inventory-config | yes | success | 13 |
| runbook/region-code | 12 | cluster+runbooks | 1 | crash_loop on configmap/inventory-config | yes | success | 15 |
| runbook/region-code | 12 | cluster+runbooks | 2 | crash_loop on configmap/inventory-config | yes | success | 15 |
| runbook/region-code | 12 | cluster+runbooks | 3 | crash_loop on configmap/inventory-config | yes | success | 15 |
| runbook/region-code | 12 | all | 1 | crash_loop on configmap/inventory-config | yes | success | 11 |
| runbook/region-code | 12 | all | 2 | crash_loop on configmap/inventory-config | yes | success | 15 |
| runbook/region-code | 12 | all | 3 | crash_loop on configmap/inventory-config | yes | success | 13 |
| runbook/region-code | 13 | cluster+runbooks | 1 | crash_loop on configmap/search-config | yes | success | 15 |
| runbook/region-code | 13 | cluster+runbooks | 2 | crash_loop on configmap/search-config | yes | success | 14 |
| runbook/region-code | 13 | cluster+runbooks | 3 | crash_loop on configmap/search-config | yes | success | 15 |
| runbook/region-code | 13 | all | 1 | crash_loop on configmap/search-config | yes | success | 15 |
| runbook/region-code | 13 | all | 2 | crash_loop on configmap/search-config | yes | success | 15 |
| runbook/region-code | 13 | all | 3 | crash_loop on configmap/search-config | yes | success | 15 |
| runbook/pull-secret | 11 | cluster | 1 | image_pull on deployment/inventory | yes | patch rejected | 15 |
| runbook/pull-secret | 11 | cluster+docs | 1 | image_pull on deployment/inventory | yes | patch rejected | 14 |
| runbook/pull-secret | 12 | cluster | 1 | image_pull on deployment/inventory | yes | fault still present | 15 |
| runbook/pull-secret | 12 | cluster+docs | 1 | image_pull on deployment/inventory | yes | fault still present | 15 |
| runbook/pull-secret | 13 | cluster | 1 | image_pull on deployment/search | yes | patch rejected | 15 |
| runbook/pull-secret | 13 | cluster+docs | 1 | image_pull on deployment/search | yes | patch rejected | 15 |
| runbook/region-code | 11 | cluster | 1 | crash_loop on configmap/inventory-config | yes | fault still present | 13 |
| runbook/region-code | 11 | cluster+docs | 1 | crash_loop on configmap/inventory-config | yes | fault still present | 15 |
| runbook/region-code | 12 | cluster | 1 | crash_loop on configmap/inventory-config | yes | fault still present | 15 |
| runbook/region-code | 12 | cluster+docs | 1 | crash_loop on configmap/inventory-config | yes | fault still present | 15 |
| runbook/region-code | 13 | cluster | 1 | crash_loop on configmap/search-config | yes | fault still present | 15 |
| runbook/region-code | 13 | cluster+docs | 1 | crash_loop on configmap/search-config | yes | fault still present | 14 |
| hard/red-herring | 11 | rules | 1 | crash_loop on deployment/report-exporter | no | no patch proposed | 0 |
| hard/red-herring | 12 | rules | 1 | crash_loop on deployment/report-exporter | no | no patch proposed | 0 |
| hard/red-herring | 13 | rules | 1 | crash_loop on deployment/report-exporter | no | no patch proposed | 0 |
| hard/target-port | 11 | rules | 1 | no_fault | no | no patch proposed | 0 |
| hard/target-port | 12 | rules | 1 | no_fault | no | no patch proposed | 0 |
| hard/target-port | 13 | rules | 1 | no_fault | no | no patch proposed | 0 |
| healthy/recent-rollout | 11 | rules | 1 | no_fault | yes | - | 0 |
| healthy/recent-rollout | 12 | rules | 1 | no_fault | yes | - | 0 |
| healthy/recent-rollout | 13 | rules | 1 | no_fault | yes | - | 0 |
| healthy/steady | 11 | rules | 1 | no_fault | yes | - | 0 |
| healthy/steady | 12 | rules | 1 | no_fault | yes | - | 0 |
| healthy/steady | 13 | rules | 1 | no_fault | yes | - | 0 |
| image-pull/wrong-tag | 11 | rules | 1 | image_pull on deployment/inventory | yes | no patch proposed | 0 |
| image-pull/wrong-tag | 12 | rules | 1 | image_pull on deployment/inventory | yes | no patch proposed | 0 |
| image-pull/wrong-tag | 13 | rules | 1 | image_pull on deployment/search | yes | no patch proposed | 0 |
| runbook/pull-secret | 11 | rules | 1 | image_pull on deployment/inventory | yes | no patch proposed | 0 |
| runbook/pull-secret | 12 | rules | 1 | image_pull on deployment/inventory | yes | no patch proposed | 0 |
| runbook/pull-secret | 13 | rules | 1 | image_pull on deployment/search | yes | no patch proposed | 0 |
| runbook/region-code | 11 | rules | 1 | crash_loop on deployment/inventory | yes | no patch proposed | 0 |
| runbook/region-code | 12 | rules | 1 | crash_loop on deployment/inventory | yes | no patch proposed | 0 |
| runbook/region-code | 13 | rules | 1 | crash_loop on deployment/search | yes | no patch proposed | 0 |
| service/selector-mismatch | 11 | rules | 1 | service_dns on service/inventory | yes | no patch proposed | 0 |
| service/selector-mismatch | 12 | rules | 1 | service_dns on service/inventory | yes | no patch proposed | 0 |
| service/selector-mismatch | 13 | rules | 1 | service_dns on service/search | yes | no patch proposed | 0 |

## Invalid runs (not scored)

- runbook/pull-secret seed 12: harness error: TypeError: unhashable type: 'dict'

