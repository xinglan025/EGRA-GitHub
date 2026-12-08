import pytest

from egra_core.constraints import BraceConstraints
from egra_core.context import product_boundary
from egra_core.requirements import DIRECTIONS, RULES


@pytest.mark.parametrize("restricted_module", ["strap", "cushion", "liner"])
def test_solver_respects_each_adjustable_modules_declared_direction_domain(restricted_module):
    case = {"configuration": "C2", "side": "left", "product": {"liner_adjustable": True},
            "participant": {"prior_migration": True}}
    boundary = product_boundary(case, {"location": "medial knee"})
    requirements = [{"parameter": rule.parameter, "direction": DIRECTIONS[rule.delta], "evidence_ids": []}
                    for rule in RULES]
    restricted = boundary["modules"][restricted_module]
    original = restricted["directions"].copy()
    required = next(DIRECTIONS[rule.delta] for rule in RULES if rule.module == restricted_module)
    restricted["directions"] = [label for label in original if label != required]
    solver = BraceConstraints(case, boundary, requirements)

    status, result = solver.validate()
    assert status == "UNRESOLVED"
    assert f"H_DIRECTIONS_{restricted_module.upper()}" in result["unsat_core"]
    assert solver.reconcile()["status"] == "unsat"

    restricted["directions"] = [required]
    assert BraceConstraints(case, boundary, requirements).validate()[0] == "VALID"
