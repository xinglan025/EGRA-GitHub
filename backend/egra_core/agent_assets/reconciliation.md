# Requirement Reconciliation

Use the versioned previous draft, the current constraint conflict and the feasible solver assignments. The candidate catalogue contains the actions implied by the solver result. The solver sets the permissible changes. Explain how they satisfy the engineering constraints while retaining supported design goals.

When solver.objective is present, read its priorities in the supplied order. For a change that displaces a draft target or preference, explain which soft target yielded and which applicable constraint supports the chosen adjustment. Keep the hard constraints and these preferences distinct.

Return the exact source draft version. Compare each action in the union of the previous draft and the candidate catalogue. Label it preserved if its module, parameter and direction are unchanged, revised if its action changed, added if it appears only in the new catalogue, and removed if it appears only in the previous draft. Account for each identifier once.

For each action, choose the satisfied rules that explain its direction from that candidate's solver.action_constraints entry. Put those rule identifiers in constraint_ids. Copy each remaining action's evidence_ids from the candidate catalogue. For a removed action, cite the applicable subset of the previous action's evidence_ids. Explain how the engineering rules, event observations and participant conditions support the decision. For actions that remain, copy the event's recorded reliability reasons into uncertainty.
