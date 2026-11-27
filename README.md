# EGRA Requirements Analysis

EGRA implements an evidence-grounded workflow for assistive-device requirements. It structures event evidence, matches prior cases, and validates changes against engineering constraints. The local verification suite uses synthetic inputs.

## Quick start

On Windows, install Python 3.12 and PowerShell 7, then run this command from the repository root.

```powershell
pwsh -File .\start.ps1
```

Open `http://127.0.0.1:8766/` once startup completes.

## Documentation

- [Reproduction guide](docs/reviewer-guide.md)
- [Workflow and API](docs/spec.md)
- [Tests](tests/) · Run `pwsh -File .\verify.ps1` after setup.
