# EGRA Requirements Analysis

EGRA demonstrates evidence-grounded requirement analysis for a simulated knee brace scenario. It takes aligned synthetic sEMG, facial action-unit samples and a fictional user statement through event structuring, case matching, requirement formulation, Z3 reconciliation and validation.

This repository contains the implementation and verification code. The startup script and tests create synthetic inputs locally. The manuscript's participant-level results require the corresponding study inputs, trained models and experimental settings.

## Run on Windows

Install Python 3.12 and PowerShell 7. From this directory:

```powershell
pwsh -File .\start.ps1
```

The first run installs pinned dependencies and prepares local synthetic inputs. The application then runs offline at `http://127.0.0.1:8766/`. Use `-Port 8767` to select another port, or run `pwsh -File .\stop.ps1` to stop it.

| Case | What to expect |
|---|---|
| `A24` | The initial strap and cushion draft triggers reconciliation. Liner retention compensates for the preload change. Revalidation produces three requirements. |
| `FACE_MISSING` | An unassessed face channel stays undetermined, and the result is flagged for review. |
| `LOCKED_LINER` | Z3 returns an unsatisfiable constraint set and the application records a handoff. |

Open **Trace Details** to inspect draft versions, evidence links, constraint decisions or exports. After explicit confirmation of a valid A24 run, a compatible case can retrieve it on a later run.

## Verify and reproduce

- [Reviewer guide](docs/reviewer-guide.md) explains how to test in a fresh environment and replay with a temporary database.
- [Workflow and API](docs/spec.md) describes the modules, stored records and routes.
- [Third-party notices](THIRD_PARTY.md) lists dependencies and vendored code.

