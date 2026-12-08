"""Compile the documented brace constraints into finite Z3 decisions."""
from dataclasses import dataclass

import z3
from z3.z3util import get_vars

from .requirements import CUSHION, DELTAS, DIRECTIONS, LINER, RULES, STRAP


@dataclass(frozen=True)
class Constraint:
    identifier: str
    label: str
    kind: str
    expression: z3.BoolRef
    evidence_ids: tuple = ()
    context_refs: tuple = ()


def soft_targets(draft, participant):
    """Prefer draft goals, then individual preferences, then unchanged settings."""
    priorities = []
    for rule in RULES:
        parameter = rule.parameter
        if parameter in draft:
            priorities.append({"id": f"preserve_initial_{parameter}", "parameter": parameter, "target": draft[parameter]})
    for rule in RULES:
        parameter = rule.parameter
        preference = participant.get("preferred_directions", {}).get(parameter)
        if preference is not None:
            priorities.append({"id": f"prefer_individual_{parameter}", "parameter": parameter,
                               "target": DELTAS[preference]})
    for rule in RULES:
        parameter = rule.parameter
        if parameter not in draft:
            priorities.append({"id": f"avoid_unneeded_{parameter}_change", "parameter": parameter, "target": 0})
    return priorities


class BraceConstraints:
    """One Z3 context per validation; no shared solver state across workers."""

    def __init__(self, case, boundary, requirements):
        self.context = z3.Context()
        self.participant = case["participant"]
        self.variables = {rule.parameter: z3.Int(rule.parameter, ctx=self.context) for rule in RULES}
        strap, cushion, liner = (self.variables[rule.parameter] for rule in RULES)
        contact, migration, adjustable = (
            z3.Bool(name, ctx=self.context) for name in ("contact_pressure", "prior_migration", "liner_adjustable")
        )
        evidence = {item["parameter"]: tuple(item["evidence_ids"]) for item in requirements}
        modules = boundary["modules"]
        self.case_facts = {contact: True, migration: self.participant["prior_migration"],
                           adjustable: modules["liner"]["adjustable"]}
        self.constraints = [
            Constraint("H_DOMAIN", "Ordinal directions −1 / 0 / +1", "hard",
                       z3.And(*(z3.And(-1 <= value, value <= 1) for value in self.variables.values()))),
            Constraint("E_CONTACT", "Grounded contact pressure", "evidence", contact,
                       tuple(dict.fromkeys(ref for rule in (STRAP, CUSHION)
                                           for ref in evidence.get(rule.parameter, ())))),
            Constraint("E_MIGRATION", "Participant migration prior", "context",
                       migration == case["participant"]["prior_migration"],
                       context_refs=("/context/participant_prior/prior_migration",)),
            Constraint("E_ADJUSTABLE", "Current liner boundary", "context",
                       adjustable == modules["liner"]["adjustable"],
                       context_refs=("/context/product_boundary/modules/liner/adjustable",)),
            # Direct contact goals originate in the draft. The stability dependency below can add a liner action.
            *(Constraint(rule.rule_id, rule.engineering_relation, "domain_rule",
                         z3.Implies(contact, self.variables[rule.parameter] == rule.delta), evidence[rule.parameter])
              for rule in (STRAP, CUSHION) if rule.parameter in evidence),
            Constraint("D3_STABILIZATION", "Retain stabilization when migration is reported", "domain_rule",
                       z3.Implies(migration, z3.Or(strap >= 0, liner == LINER.delta))),
            Constraint(LINER.rule_id, LINER.engineering_relation, "domain_rule",
                       z3.Implies(z3.And(migration, strap == STRAP.delta), liner == LINER.delta),
                       evidence.get(LINER.parameter, ())),
            Constraint("H_FIXED_LINER", "The fixed liner retains its current setting", "hard",
                       z3.Implies(z3.Not(adjustable), liner == 0),
                       context_refs=("/context/product_boundary/modules/liner/adjustable",)),
            Constraint("D5_NO_UNNEEDED_CHANGE", "Retain the liner unless a preload reduction needs retention support",
                       "domain_rule", z3.Implies(z3.Not(z3.And(migration, strap == STRAP.delta)), liner == 0)),
        ]
        for rule in RULES:
            module = modules[rule.module]
            variable = self.variables[rule.parameter]
            if rule is not LINER and rule.parameter not in evidence:
                self.constraints.append(Constraint(
                    f"H_KEEP_UNSELECTED_{rule.module.upper()}", "Retain the unselected contact parameter", "hard",
                    variable == 0,
                ))
            allowed = self.participant.get("allowed_directions", {}).get(rule.parameter)
            if allowed is not None:
                choices = [variable == delta for direction, delta in DELTAS.items() if delta == 0 or direction in allowed]
                self.constraints.append(Constraint(
                    f"H_INDIVIDUAL_{rule.module.upper()}", f"Individual restriction on {rule.parameter}", "hard",
                    z3.Or(*choices), context_refs=(f"/context/participant_prior/allowed_directions/{rule.parameter}",),
                ))
            if module["adjustable"] and set(module["directions"]) != DELTAS.keys():
                allowed = [variable == delta for direction, delta in DELTAS.items() if direction in module["directions"]]
                self.constraints.append(Constraint(
                    f"H_DIRECTIONS_{rule.module.upper()}", f"Declared directions for {rule.parameter}", "hard",
                    z3.Or(*allowed) if allowed else z3.BoolVal(False, ctx=self.context),
                    context_refs=(f"/context/product_boundary/modules/{rule.module}/directions",),
                ))
            if rule is not LINER and (not module["installed"] or not module["adjustable"]):
                self.constraints.append(Constraint(
                    f"H_FIXED_{rule.module.upper()}", f"{rule.module} is absent or fixed", "hard",
                    variable == 0,
                    context_refs=(f"/context/product_boundary/modules/{rule.module}",),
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

    def _trace(self, constraints, core, solution):
        trace = []
        for item in constraints:
            row = {"id": item.identifier, "label": item.label, "kind": item.kind, "expression": str(item.expression),
                   "evidence_ids": list(item.evidence_ids),
                   "satisfied": (z3.is_true(solution.eval(item.expression)) if solution is not None
                                 else False if item.identifier in core else None)}
            if item.context_refs:
                row["context_refs"] = list(item.context_refs)
            if solution is not None:
                expression = item.expression
                conclusion = expression.arg(1) if z3.is_implies(expression) else expression
                names = {str(variable) for variable in get_vars(conclusion)}
                row["constrained_parameters"] = [name for name in self.variables if name in names]
                row["active"] = (not z3.is_implies(expression)
                                 or z3.is_true(solution.eval(expression.arg(0), model_completion=True)))
            trace.append(row)
        return trace

    def verifies_assignment(self, assignment, recorded_trace, *, include_draft):
        """Evaluate archived directions against the original facts and rederive their rule sources."""
        if set(assignment) != set(self.variables) or any(type(value) is not int for value in assignment.values()):
            return False
        solution = z3.Model(ctx=self.context)
        for variable, value in self.case_facts.items():
            solution.update_value(variable, z3.BoolVal(value, ctx=self.context))
        for name, variable in self.variables.items():
            solution.update_value(variable, z3.IntVal(assignment[name], ctx=self.context))
        constraints = self.constraints + self._draft_constraints() if include_draft else self.constraints
        trace = self._trace(constraints, (), solution)
        return all(row["satisfied"] for row in trace) and trace == recorded_trace

    def _result(self, solver, result, constraints):
        core = [str(item) for item in solver.unsat_core()] if result == z3.unsat else []
        solution = solver.model() if result == z3.sat else None
        model = ({name: solution.eval(variable, model_completion=True).as_long() for name, variable in self.variables.items()}
                 if solution is not None else None)
        trace = self._trace(constraints, core, solution)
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
        priorities = soft_targets(self.draft, self.participant)
        for preference in priorities:
            variable = self.variables[preference["parameter"]]
            optimizer.add_soft(variable == preference["target"], weight=1, id=preference["id"])
        result = optimizer.check()
        outcome = self._result(optimizer, result, self.constraints)
        for preference in priorities:
            preference["satisfied"] = (
                outcome["model"][preference["parameter"]] == preference["target"] if outcome["model"] else None
            )
        outcome["objective"] = {"ordering": "lexicographic", "priorities": priorities}
        return outcome
