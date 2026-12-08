# Reviewer guide

This replay exercises the requirement-analysis workflow in manuscript Sections 3.1–3.3 and Algorithm 1 with seeded synthetic data. The cases use fictional participants, a C2 brace scenario, two sEMG channels and synthetic facial action units.

## Reproduce the checks

Run from the repository root with Python 3.12 and PowerShell 7. Node.js runs the frontend regression check.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
node .\tests\test_restored_frontend.cjs
```

With a configured Python environment, locally available Playwright and Chrome, run `node tools/verify_browser.cjs .` for an optional browser check of a fresh checkout.

For an isolated browser replay, open a new PowerShell terminal and run the commands below. Startup generates synthetic inputs and an empty SQLite database. When Uvicorn is ready, open `http://127.0.0.1:8767/`.

```powershell
$reviewRoot = Join-Path ([IO.Path]::GetTempPath()) ('egra-review-' + [guid]::NewGuid())
$env:EGRA_DATA_ROOT = Join-Path $reviewRoot 'datasets'
$env:EGRA_DB_PATH = Join-Path $reviewRoot 'runs.sqlite3'
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
.\.venv\Scripts\python.exe -m uvicorn egra_core.main:app --host 127.0.0.1 --port 8767
```

## Case replay and checks

| Case or check | Expected observation |
|---|---|
| Synthetic `A24` | The initial draft reduces strap preload and increases cushion contact area. The validator reports `RECONCILE`. Z3 selects liner retention to maintain stability, and revalidation returns `VALID` with three evidence-linked requirements. |
| Confirm `A24`, then run `FACE_MISSING` | The run uses the matched route and records its historical source. Facial consistency is undetermined and the result is flagged for review. |
| `LOCKED_LINER` | `UNRESOLVED` with the conflicting product limit and retention constraint. The record contains an expert handoff and confirmation is disabled. |
| `test_grid_replay_from_actual_input_files` | 1.0 s windows on a 0.5 s grid with a ±1.0 s expanded anchor. Also checks inactive signal, a missing anchor and contradictory laterality. |
| `test_successful_retry_is_bounded_traced_and_learned` | A transient sensing read failure recovers on retry and the validated action survives restart. Permanent or exhausted recovery is handed off. |

In **Trace Details**, download JSON or HTML for a run. The JSON contains the structured evidence and field links, selected case and differences, versioned drafts, each validation result and constraint trace, the optimization objective, execution counters and any handoff. The HTML includes a representative schematic only when it is aligned with the selected facial observation and matches its stored SHA-256 fingerprint.

## Prepare local inputs

### Case-matching evaluation folds

In each of five folds, 24 training participants contribute four candidate events each. The study reserves 24 of the 96 candidates for verification and uses the other 72 event–requirement records as Case Memory. The case-matching evaluation uses 40 queries from test participants across all five folds. Downstream ablations and comparisons use the same 72-record memory for the corresponding fold.

Supply two UTF-8 CSV files from a private directory outside the checkout. Both use fold numbers 1 through 5.

| Local manifest | Required columns | Membership |
| --- | --- | --- |
| Participant assignments | `fold`, `subject_id`, `split` | One row per participant per fold. Each fold assigns the same cohort to `train` (24), `validation` (8) and `test` (8). Each participant is held out for testing once. |
| Selected records | `fold`, `subject_id`, `case_id`, `role` | Use `memory` or `verification` for training records and `query` for selected test records. A case ID identifies the same event across folds and appears at most once within a fold. The recorded memberships determine how the 24 reserved events and 40 queries are distributed. |

```powershell
python backend/egra_core/case_folds.py ../private/records.csv --participants ../private/participants.csv
```

The command reads the two manifests locally and prints per-fold counts. In Python, `split_case_bank(records, participants)` returns `memory`, `verification` and `queries` for each fold in input order. A legacy `owner_test_fold` manifest needs the original training assignments, verification selections and test-query selections before it can be used. The interactive workbench retrieves confirmed cases from its own local history.

For the downstream requirements evaluation (§4.1 and Figure 4), 371 of 391 reference events had a localized window in the preselected out-of-fold predictions. Stratified selection yielded one complete event per participant, or 40 cases. For Tables 7–10, RICR and ESR pool finalized requirement items. Key-need Recall, KRC and CCSR average runs within each case and then average cases. For paired comparisons, all five scores are computed per run and averaged within case, with zero assigned to each run-level score for runs without a scorable final output.

### Workbench inputs

The pinned environment can generate the synthetic test inputs locally. The server produces the same fixtures automatically when the data directory is empty.

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
.\.venv\Scripts\python.exe -m egra_core.generate --root .\datasets
```

The 3D view is optional. To build its schematic model locally, install the build dependency and run the generator from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pip install trimesh==4.8.3
.\.venv\Scripts\python.exe .\scripts\generate_synthetic_brace.py
```

## Implementation map

| Source | Responsibility |
|---|---|
| `backend/egra_core/generate.py`, `sensing.py` | Seeded observations and numerical inference. Synthetic reference intervals in `ground_truth.json` are used by verification outside inference. |
| `backend/egra_core/evidence.py`, `context.py` | Event fields and literal spans, product scope, structurally compatible case selection and ranking. |
| `backend/egra_core/requirements.py`, `constraints.py` | Evidence-grounded draft formation, adaptation and finite-domain Z3 validation and optimization. |
| `backend/egra_core/workflow.py` | LangGraph transitions, shared validation, reconciliation and bounded recovery. |
| `backend/egra_core/storage.py`, `main.py` | Atomic persistence, confirmation, API and reports. |

## Correspondence to the manuscript

- **Sections 3.1–3.2.** The standard replay uses a locally generated sustained-RMS synthetic case. Setting `localization_mode` to `candidate_grid_rms` in an isolated manifest uses the manuscript's candidate geometry with baseline-normalized RMS scoring. A missing anchor is routed to evidence recovery in this replay. The replay uses a Gaussian prototype classifier fitted to synthetic RMS references, PSPI from synthetic AU samples and a controlled Chinese vocabulary with literal spans. Explicit task descriptions support sit-to-stand, stair descent, level walking and stair ascent. A task label alone leaves the subphase unknown. The synthetic confidence threshold is 0.60. Explicit cross-modal contradictions and insufficient confidence require review before finalization.
- **Equation 11 and the matched route.** Confirmed cases are screened for compatible configuration, product, location and sensation. Local ranking uses controlled event fields including measured severity and any reported subphase. Task agreement and the recorded migration prior break score ties. The selected history supplies its design goals, actions, recorded context and differences. Each adaptation that keeps the same goal, target and action must cite the recorded difference that motivated it.
- **Equations 12–17 and Figure 3.** Both skills receive the event, applicable participant prior, case match and product boundary. Formulation selects supported contact adjustments from the eligible C2 catalogue. Reconciliation takes the previous draft with its rationale, the conflict, and the solver's feasible assignments and ordered priorities. A cited rule must be active at that assignment and govern the parameter being explained. The retention dependency can add a liner adjustment when reduced preload and a migration prior require it. Excluded contact actions stay excluded.
- **Equation 18 and Algorithm 1.** Both draft versions return to the same validator. A transient sensing read can be retried at its checkpoint using a compatible validated recovery strategy. Each run allows five model calls, two reconciliation cycles and two recovery cycles. A handoff carries the current draft, event, reasons and the sources of conflicting constraints. The automated path ends at handoff. Before confirmation the public workbench rechecks the recorded assignments, active rules and rule sources against the frozen inputs and draft. Reviewers can confirm or withdraw validated records. Expert revision after handoff is handled outside this workbench.
- **Section 4.** Reproducing the participant-level experiments requires original inputs, fold assignments, trained models, calibration, device resources and expert references. The fold checker implements membership selection. The workbench's tests exercise its workflow using locally generated synthetic inputs. Model settings are described in the [workflow guide](spec.md#api).

See [THIRD_PARTY.md](../THIRD_PARTY.md) for dependencies and licenses.

### Inspect the contracts

| Reviewer question | Public implementation |
|---|---|
| What was observed, what was normalized, and which fields remain unknown? | [Event Schema](../backend/egra_core/agent_assets/event.schema.json) and [field dictionary](../backend/egra_core/agent_assets/event-fields.md). New events include raw span offsets, the measured sEMG class and confidence, timed facial evidence when available, and the reliability state. |
| What does the model actually see and return? | [Agent prompt](../backend/egra_core/agent_assets/agent.md), [formulation](../backend/egra_core/agent_assets/formulation.md), [reconciliation](../backend/egra_core/agent_assets/reconciliation.md), [output schemas](../backend/egra_core/agent_assets/skills.schema.json) and [input projection and validation](../backend/egra_core/agent_skills.py). |
| Which decisions are enforced by code? | [Workflow and budgets](../backend/egra_core/agent_assets/workflow.json), [evidence bindings](../backend/egra_core/evidence_contract.py), [Z3 constraints](../backend/egra_core/constraints.py) and [archived decision checks](../backend/egra_core/requirements.py). Exact references and engineering feasibility can be checked mechanically. Table C1 also requires independent expert judgments on the meaning and sufficiency of the supporting evidence. |

## Evidence and review

When sustained-RMS analysis finds no measured activation, the case enters evidence recovery. The recorded coarse anchor remains available for diagnosis. A task-level negative in candidate-grid mode requires a confident physiological baseline and a current statement denying discomfort.

Each sensing attempt fingerprints the signal, AU and calibration bytes it actually reads. Historical media must match their stored fingerprints. The selected face also requires agreement between the observed and recorded frame times. Refreshing a saved run retrieves its latest human decision. An offline refresh retains the cached snapshot and disables review writes.

