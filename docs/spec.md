# Workflow and API

The application serves a single-page interface, synthetic assets and a JSON API from the same FastAPI server. It uses NumPy/SciPy for signal processing, LangGraph for orchestration, Z3 for ordinal design constraints and SQLite for persisted runs and memories.

## Inputs and outputs

The case manifest defines the synthetic signal and optional AU paths, coarse anchor, original fictional statement, participant prior and product configuration. The local generator writes the manifest and evidence files to the configured data directory. Inference reads detector inputs and synthetic calibration. The generation truth is available separately for testing.

```mermaid
flowchart LR
    Case["Synthetic case"] --> Sensing["Localize and extract evidence"]
    Sensing --> Ground["Bind event fields and look up context"]
    Ground --> Draft["Formulate requirements"]
    Draft --> Validate["Validate draft"]
    Validate -->|RECONCILE| Solve["Reconcile with Z3"]
    Solve --> Validate
    Validate -->|Recoverable I/O| Sensing
    Validate -->|Final outcome| Store["Save result or expert handoff"]
    Store -->|Explicit confirmation| Memory["Confirmed case memory"]
```

A24 typically produces `RECONCILE` then `VALID`. A fixed liner produces `UNRESOLVED` with a conflict trace. Missing or conflicting required evidence produces `RECOVER` and a handoff when automatic recovery is unavailable. A supported negative candidate-grid result is `NO_DISCOMFORT` and has no event draft. Only explicitly confirmed `VALID` runs enter case memory.

A stored run includes case metadata, analysis, event field links, product boundary, case match and differences, requirements, versioned drafts, solver and validation traces, execution counters, stage timings, confirmation, and any handoff. The `persist` stage measures snapshot preparation. SQLite commits the complete snapshot once. The frontend displays the returned stage and requirement state after the synchronous request.

## API

| Request | Result |
|---|---|
| `GET /api/health` | Application identity and health. |
| `GET /api/cases` | Synthetic case manifest. |
| `POST /api/runs` with `{"case_id":"A24"}` | Analyze a case, persist the run and return the complete record. |
| `GET /api/runs` | Saved run summaries. |
| `GET /api/runs/{run_id}` | Complete saved run. |
| `GET /api/runs/{run_id}/events` | Recorded workflow stages. |
| `POST /api/runs/{run_id}/confirm` with `{"decision":"confirm","notes":"…"}` | Store a review decision. Use `reject` to withdraw a confirmed record. Non-VALID confirmation returns HTTP 409. |
| `GET /api/runs/{run_id}/export` | Download the complete result as JSON. |
| `GET /api/runs/{run_id}/report` | Download a self-contained HTML run report. |

The connection status reflects the live request. The main page keeps the three-column layout with four displayed phases. The optional schematic GLB can be built locally to enable drag, zoom, reset, rotation and strap/cushion highlighting. The liner has no separate mesh. Invalid analytical results clear highlights and prevent confirmation.

See the [reviewer guide](reviewer-guide.md) for the correspondence to the manuscript and the scope of the synthetic implementation.

