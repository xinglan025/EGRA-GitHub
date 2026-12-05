"""Compile the documented brace constraints into finite Z3 decisions."""
from dataclasses import dataclass

import z3

from .requirements import CUSHION, DELTAS, DIRECTIONS, LINER, RULES, STRAP


@dataclass(frozen=True)
class Constraint:
    identifier: str
    label: str
    kind: str
    expression: z3.BoolRef
    evidence_ids: tuple = ()


class BraceConstraints:
    """One Z3 context per validation; no shared solver state across workers."""

    def __init__(self, case, boundary, requirements):
        self.context = z3.Context()
        self.variables = {rule.parameter: z3.Int(rule.parameter, ctx=self.context) for rule in RULES}
        strap, cushion, liner = (self.variables[rule.parameter] for rule in RULES)
        contact, migration, adjustable = (
            z3.Bool(name, ctx=self.context) for name in ("contact_pressure", "prior_migration", "liner_adjustable")
        )
        evidence = {item["parameter"]: tuple(item["evidence_ids"]) for item in requirements}
        modules = boundary["modules"]
        self.constraints = [
            Constraint("H_DOMAIN", "Ordinal directions −1 / 0 / +1", "hard",
                       z3.And(*(z3.And(-1 <= value, value <= 1) for value in self.variables.values()))),
            Constraint("E_CONTACT", "Grounded contact pressure", "evidence", contact,
                       evidence.get(STRAP.parameter, ())),
            Constraint("E_MIGRATION", "Participant migration prior", "context",
                       migration == case["participant"]["prior_migration"]),
            Constraint("E_ADJUSTABLE", "Current liner boundary", "context",
                       adjustable == modules["liner"]["adjustable"]),
            # This scoped demonstration requires both contact-relief actions.
            Constraint(STRAP.rule_id, STRAP.engineering_relation, "domain_rule",
                       z3.Implies(contact, strap == STRAP.delta), evidence.get(STRAP.parameter, ())),
            Constraint(CUSHION.rule_id, CUSHION.engineering_relation, "domain_rule",
                       z3.Implies(contact, cushion == CUSHION.delta), evidence.get(CUSHION.parameter, ())),
            Constraint("D3_STABILIZATION", "Retain stabilization when migration is reported", "domain_rule",
                       z3.Implies(migration, z3.Or(strap >= 0, liner == LINER.delta))),
            Constraint(LINER.rule_id, LINER.engineering_relation, "domain_rule",
                       z3.Implies(z3.And(migration, strap == STRAP.delta), liner == LINER.delta),
                       evidence.get(LINER.parameter, ())),
            Constraint("H_FIXED_LINER", "The fixed liner retains its current setting", "hard",
                       z3.Implies(z3.Not(adjustable), liner == 0)),
            Constraint("D5_NO_UNNEEDED_CHANGE", "Without a migration prior, retain the liner", "domain_rule",
                       z3.Implies(z3.Not(migration), liner == 0)),
        ]
        for rule in RULES:
            module = modules[rule.module]
            variable = self.variables[rule.parameter]
            if module["adjustable"] and set(module["directions"]) != DELTAS.keys():
                allowed = [variable == delta for direction, delta in DELTAS.items() if direction in module["directions"]]
                self.constraints.append(Constraint(
                    f"H_DIRECTIONS_{rule.module.upper()}", f"Declared directions for {rule.parameter}", "hard",
                    z3.Or(*allowed) if allowed else z3.BoolVal(False, ctx=self.context),
                ))
            if rule is not LINER and (not module["installed"] or not module["adjustable"]):
                self.constraints.append(Constraint(
                    f"H_FIXED_{rule.module.upper()}", f"{rule.module} is absent or fixed", "hard",
                    variable == 0,
                ))
        self.draft = {item["parameter"]: DELTAS[item["direction"]] for item in requirements}

    def _draft_constraints(self):
        return [
            Constraint(f"DRAFT_{parameter.upper()}", f"Current draft assignment for {parameter}",
                       "draft_assignment", variable == self.draft.get(parameter, 0))
            for parameter, variable in self.variables.items()
        ]

    def _solver(self, constraints):
        solver = z3.Solver(ctx=self.context)
        solver.set(timeout=5000)
        for item in constraints:
            solver.assert_and_track(item.expression, z3.Bool(item.identifier, ctx=self.context))
        return solver

    def _result(self, solver, result, constraints):
        core = [str(item) for item in solver.unsat_core()] if result == z3.unsat else []
        model = None
        if result == z3.sat:
            solution = solver.model()
            model = {parameter: solution.eval(variable, model_completion=True).as_long()
                     for parameter, variable in self.variables.items()}
        trace = [
            {"id": item.identifier, "label": item.label, "kind": item.kind, "expression": str(item.expression),
             "evidence_ids": list(item.evidence_ids),
             "satisfied": True if result == z3.sat else False if item.identifier in core else None}
            for item in constraints
        ]
        return {
            "engine": "Z3 finite Bool/Int constraints", "status": str(result), "model": model,
            "unsat_core": core, "trace": trace, "domain": {str(delta): label for delta, label in DIRECTIONS.items()},
            "message": ("All asserted constraints are satisfiable." if result == z3.sat else
                        "Incompatible constraints: " + ", ".join(core) if result == z3.unsat else
                        "Feasibility undetermined: " + solver.reason_unknown()),
            "disclaimer": "Ordinal demo rules. No numerical setting or physical safety determination.",
        }

    def validate(self):
        """Distinguish an infeasible product scope from a fixable draft conflict."""
        hard_solver = self._solver(self.constraints)
        hard_result = hard_solver.check()
        if hard_result != z3.sat:
            return "UNRESOLVED", self._result(hard_solver, hard_result, self.constraints)
        constraints = self.constraints + self._draft_constraints()
        draft_solver = self._solver(constraints)
        draft_result = draft_solver.check()
        status = {"sat": "VALID", "unsat": "RECONCILE"}.get(str(draft_result), "UNRESOLVED")
        return status, self._result(draft_solver, draft_result, constraints)

    def reconcile(self):
        """Satisfy hard constraints first, then preserve draft and existing settings."""
        optimizer = z3.Optimize(ctx=self.context)
        optimizer.set(timeout=5000, priority="lex")
        for item in self.constraints:
            optimizer.assert_and_track(item.expression, z3.Bool(item.identifier, ctx=self.context))
        priorities = []
        for parameter, variable in self.variables.items():
            if parameter in self.draft:
                identifier, target = f"preserve_initial_{parameter}", self.draft[parameter]
            else:
                identifier, target = f"avoid_unneeded_{parameter}_change", 0
            optimizer.add_soft(variable == target, weight=1, id=identifier)
            priorities.append({"id": identifier, "parameter": parameter, "target": target})
        result = optimizer.check()
        outcome = self._result(optimizer, result, self.constraints)
        for preference in priorities:
            preference["satisfied"] = (
                outcome["model"][preference["parameter"]] == preference["target"] if outcome["model"] else None
            )
        outcome["objective"] = {"ordering": "lexicographic", "priorities": priorities}
        return outcome
