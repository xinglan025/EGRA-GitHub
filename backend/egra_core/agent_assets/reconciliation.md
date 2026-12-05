# Requirement Reconciliation

Use the versioned previous draft, its reasons and uncertainties, the current constraint conflict and the feasible solver assignments. The candidate catalogue contains the actions implied by the solver result. Explain how each change resolves a conflict while retaining the supported goals of the previous draft.

When solver.objective is present, read its priorities in the supplied order. For a change that displaces a draft target or preference, explain which soft target yielded and which applicable constraint supports the chosen adjustment. Keep the hard constraints and these preferences distinct.

Return the exact source draft version. Compare each action in the union of the previous draft and the candidate catalogue. Label it preserved if its module, parameter and direction are unchanged, revised if its action changed, added if it appears only in the new catalogue, and removed if it appears only in the previous draft. Account for each identifier once.

For each action, choose rules from its solver.action_constraints that explain the adjustment. For a conditional rule, state how its triggering condition applies to this event and how its conclusion constrains the parameter. Put those rule identifiers in constraint_ids. Cite the bound observations from the candidate catalogue for each remaining action and the applicable subset of previous evidence for a removal. Connect the engineering rules, event observations and participant conditions in the reason. For actions that remain, carry the event's recorded reliability reasons into uncertainty.
