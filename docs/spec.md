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

The Requirement Analysis Agent uses one formulation skill and one reconciliation skill. Both receive the measured event, participant prior, case match and product boundary. The same validator checks each draft. Workflow v5 writes event schema v3. The schema retains extracted spans even when their normalized value is unknown. A representative still references a verified run media slot; the facial quality in the reliability state agrees with the recorded observation. Low sEMG confidence or observed cross-modal conflict sets the evidence risk flag. Missing facial evidence gives undetermined consistency and requests review. Solver infeasibility can also trigger review. See the [event field dictionary](../backend/egra_core/agent_assets/event-fields.md), [skill output schemas](../backend/egra_core/agent_assets/skills.schema.json) and [workflow configuration](../backend/egra_core/agent_assets/workflow.json).

The supported participant prior includes the recorded migration history and two optional engineering declarations. `allowed_directions` maps each declared parameter to the directions of permissible change. Keeping its current setting is always allowed; an empty list permits only that setting. `preferred_directions` maps a parameter to one preferred direction. The supported parameter names are `strap_preload`, `cushion_contact_area` and `liner_retention`. Directions are `decrease`, `retain` and `increase`. Preferences rank feasible assignments after supported draft goals. They cannot initiate an adjustment without an eligible action or a required dependency. Free-text fitting histories and sensitivities require interpretation outside this public profile.

The default mode is `offline`. For an API-backed run, set `EGRA_AGENT_MODE` to `deepseek` with `DEEPSEEK_API_KEY`, or `glm` with `ZAI_API_KEY`, in the shell used to start the server. Both providers share the same skills, output contract and workflow. The health response identifies the selected mode and requested model. Successful model requests store a provider receipt in the run. Selecting an API-backed mode sends the current skill input to the chosen provider.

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

## Run review and historical media

Run creation, detail and review responses include the `X-EGRA-Confirmable` header. The server checks measured evidence, product limits, the final draft and solver trace. The history list, workspace and HTML report show `UNVERIFIED` when a saved `VALID` outcome fails that check. A readable record remains available for JSON export. An unreadable record stays in the list and its detail and export routes return HTTP 409. The events route returns the named stages recorded in a readable snapshot, or an empty list when none were recorded. Confirming an ineligible record returns HTTP 409. Rejecting a record withdraws it from retrieval.

`GET /api/runs/{run_id}/media/{slot}` serves bytes matching the run's stored digest. Missing or changed media return HTTP 404. The three generated cases use the slots `face`, `movement`, `movement-1` through `movement-4`, and `video`. The health endpoint identifies this distribution as `public-synthetic` even before the optional model has been generated.

