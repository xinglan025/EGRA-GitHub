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

The evaluation uses five participant-disjoint query folds. Each participant contributes four records. For a given fold, all 32 records from its eight participants form the query set. All 128 records from the other 32 participants form the retrieval bank. Each record is queried once and is available for retrieval in the other four folds.

To check a privately supplied membership manifest with Python, run:

```powershell
python backend/egra_core/case_folds.py path/to/case_bank.csv
```

The CSV requires `case_id`, `subject_id` and `owner_test_fold` (1–5). If the manifest includes `in_fold_1` through `in_fold_5`, the command checks those columns against participant membership. It prints per-fold counts. Evaluation code can call `split_case_bank(records)` and pass each fold's `memory` and `queries` records to its retrieval system. The interactive workbench retrieves previously confirmed cases from its own SQLite database. It can start with an empty history.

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

- **Sections 3.1–3.2.** The standard replay uses the supplied sustained-RMS synthetic case. Setting `localization_mode` to `candidate_grid_rms` in an isolated manifest uses the manuscript's candidate geometry with baseline-normalized RMS scoring. A missing anchor is routed to evidence recovery in this replay. The replay uses a Gaussian prototype classifier fitted to synthetic RMS references, PSPI from synthetic AU samples and a controlled Chinese vocabulary with literal spans. An unavailable trigger phase stays unknown. The synthetic confidence threshold is 0.60. Explicit cross-modal contradictions and insufficient confidence require review before finalization.
- **Sections 3.2.3–3.3.** The replay ranks structurally compatible confirmed cases by controlled semantic overlap and task agreement. Matched records identify reusable requirements from the supported catalog. Current evidence supplies their links and current context supplies the applicable constraints. C2 rules mandate the strap and cushion relief actions and maintain retention when migration is reported. Z3 prefers preserving current draft directions and avoiding unnecessary changes within the feasible set.
- **Algorithm 1.** The same validator checks initial and reconciled drafts. A handoff carries the current draft, evidence, reasons and any inconsistent constraints. The local policy retries transient I/O at most twice and records a strategy after successful validation. `RECOVER` is retained in the API for runs needing evidence or human review. `NO_DISCOMFORT` is the supported synthetic negative outcome.
- **Section 4.** Reproducing the participant-level experiments requires original inputs, fold assignments, trained models, calibration, device resources and expert references. The fold checker implements membership selection. The workbench's tests exercise its workflow using locally generated synthetic inputs. Model settings are described in the [workflow guide](spec.md#api).

See [THIRD_PARTY.md](../THIRD_PARTY.md) for dependencies and licenses.

## Evidence and review

When sustained-RMS analysis finds no measured activation, the case enters evidence recovery. The recorded coarse anchor remains available for diagnosis. A task-level negative in candidate-grid mode requires a confident physiological baseline and a current statement denying discomfort.

Each sensing attempt fingerprints the signal, AU and calibration bytes it actually reads. Historical media must match their stored fingerprints. The selected face also requires agreement between the observed and recorded frame times. Refreshing a saved run retrieves its latest human decision. An offline refresh retains the cached snapshot and disables review writes.

