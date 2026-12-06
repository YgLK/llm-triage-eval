# Roadmap

The plan for the incident triage project. The [design doc](docs/design/incident-triage.md) says what the system is, and the [decisions article](wiki/triage/incident-triage-decisions.md) says why.

## Version 1

| Milestone | Scope | Status |
|---|---|---|
| M1 | Spike: one fault, cluster tools, one model run | Done |
| M2 | Scenario format, harness, two plain faults, two healthy controls | Done |
| M3 | Fix validation, application and checks, with global rules | Done |
| M4 | Hand-written agent loop, structured answer, traces | Done |
| M5 | Runbooks with distractors, runbook index, runbook and hard scenarios | Done |
| M6 | Public docs search and the two docs arms | Done. No docs-dependent scenario could be built. |
| M7 | Predictions committed, then one full run on unseen seeds | Done. 20 of 23 predictions held. |
| M8 | README, case study and results | Done |

Version 1 is finished: the case study's results come from M7, and each prediction is shown next to its outcome.

## After M7

M7 is the last full run for version 1. What it shows is handled in one of three ways:

- **A scoring or report problem:** rescore from the saved results. Nothing is rerun.
- **A bug in one scenario or one arm:** rerun those cells and merge them.
- **A weakness in the agent:** report it. Fixing the agent and re-evaluating on the same scenarios would be tuning against the test set.

## Known gaps in version 1

These are stated in the case study and are not planned for version 1.

- App images are pinned by tag, not by digest.
- The fix validator accepts a patch with a misspelled top-level field and applies it as a change to nothing. The run is scored correctly as a failed fix.
- One M7 run is invalid because of a validator crash, fixed after the run. It was not repeated.
- The harness does not check for leftover cluster-scoped objects.
- The provider is pinned by name. DeepInfra serves this model from two endpoint tiers, and the tier is not pinned.

## Version 2 candidates

Each of these is a new experiment with its own predictions, not a continuation of version 1.

| Idea | Why |
|---|---|
| A second model on the same seeds | A source effect can't be separated from a model effect with one model. |
| Harder scenarios | Both hard scenarios are solved every time. A harder one needs the misleading signal on the faulty service itself, or a cause two hops from the symptom. |
| Abstention when the fact is missing | Without the runbook the agent guessed a value in all 12 runs and never answered `unknown`. Healthy controls are not the problem: M7 had no false alarms in 72 runs. |
| Harder distractors | The earlier model sometimes followed a stale runbook. This one never did in 18 runs, so the distractors no longer separate anything. |
| Let the harness patch a ServiceAccount | Three correct fixes in M7 were rejected because they also patched the ServiceAccount, where the fault was injected. A replay showed they work. Allowing the kind in an evaluation needs its own safety rules first. |
| Running scenarios in parallel | A full run takes hours because runs are serial. Namespaces are already independent. |
| A k8sgpt baseline | A comparison with an existing tool, beyond the rules baseline. |
| Multi-fault scenarios and a prompt-injection fault | Closer to real incidents, and a test of the read-only boundary under attack. |
| Reporting unrelated faults | Implemented, not yet run. The agent can list broken objects outside the incident in `other_findings`, scored apart from the fix. Only `hard/red-herring` has an unrelated fault, so the number rests on one template until more scenarios carry one. |
| Applying a proposed patch to a healthy namespace | Measures harm when the agent proposes a fix where nothing is wrong. |

## Earlier plan

The roadmap for the documentation Q&A project is kept in [docs/archive/LEGACY_ROADMAP.md](docs/archive/LEGACY_ROADMAP.md).
