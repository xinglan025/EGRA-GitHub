# EGRA

EGRA helps engineers turn a moment of discomfort into a design requirement for a rehabilitation assistive device.

Consider a knee brace that presses against the inside of the knee as its wearer walks downstairs. Loosening the strap could ease the pressure. But if the brace has slipped before, what will keep it in place? EGRA brings those two concerns into the same design decision. An engineer can follow a proposed adjustment back to the wearer’s words, the measurements from that moment and the constraints on the brace.

## From a wearing event to a design requirement

1. **Locate the discomfort.** EGRA identifies an interval in the surface electromyography (sEMG) signal and brings it together with the wearer’s report and any available facial response. The event record links each observation to its source and marks where the evidence is uncertain.
2. **Draft a change.** The Requirement Analysis Agent considers the event alongside individual fitting conditions and relevant confirmed cases. Its formulation skill proposes which component to adjust, which parameter to change and in which direction.
3. **Resolve competing needs.** The validator checks the draft against the product’s engineering constraints. In the brace example, easing strap tension may also require more grip from the liner. The reconciliation skill explains how the draft changed. If the constraints cannot be satisfied together, the engineer receives the conflict for review.

## Run the workbench

On Windows with Python 3.12 and PowerShell 7, launch the workbench from the repository root.

```powershell
pwsh -File .\start.ps1
```

The launcher opens the workbench at `http://127.0.0.1:8766/`. The default run uses the offline agent and generates synthetic inputs locally. Select **Run Analysis** to follow a case. Open **Trace Details** to download its record, compare the drafts and inspect the evidence behind the final decision.

## Explore the implementation

| To explore | Start here |
| --- | --- |
| How an observation becomes a field in an event | [Evidence schema](backend/egra_core/agent_assets/event.schema.json) · [Field definitions](backend/egra_core/agent_assets/event-fields.md) |
| How the agent drafts and revises requirements | [Agent prompt](backend/egra_core/agent_assets/agent.md) · [Formulation skill](backend/egra_core/agent_assets/formulation.md) · [Reconciliation skill](backend/egra_core/agent_assets/reconciliation.md) |
| How a draft moves through validation and review | [Workflow configuration](backend/egra_core/agent_assets/workflow.json) · [Workflow and API](docs/spec.md) |
| How to reproduce and test a run | [Reproduction guide](docs/reviewer-guide.md) · [Test suite](tests/) · Run `pwsh -File .\verify.ps1` after setup. |
