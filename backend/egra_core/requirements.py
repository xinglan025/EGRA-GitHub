"""Formulation and reconciliation for the documented ordinal brace domain."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    requirement_id: str
    module: str
    parameter: str
    delta: int
    rule_id: str
    goal: str
    reason: str


STRAP = Rule("REQ-STRAP", "strap", "strap_preload", -1, "D1_CONTACT_RELIEF",
             "Relieve localized medial pressure", "Grounded strap pressure activates D1.")
CUSHION = Rule("REQ-CUSHION", "cushion", "cushion_contact_area", 1, "D2_CONTACT_AREA",
               "Distribute focal contact load", "Grounded medial contact pressure activates D2.")
LINER = Rule("REQ-LINER", "liner", "liner_retention", 1, "D4_RETENTION_COMPENSATION",
             "Preserve brace retention", "D3 requires stability and D4 compensates for reduced preload.")
RULES = (STRAP, CUSHION, LINER)
BY_ID = {rule.requirement_id: rule for rule in RULES}
DIRECTIONS = {-1: "decrease", 0: "retain", 1: "increase"}
DELTAS = {label: delta for delta, label in DIRECTIONS.items()}
RULE_FIELDS = {
    STRAP.requirement_id: ("location", "sensation", "contributing_factor"),
    CUSHION.requirement_id: ("location", "sensation", "severity"),
    LINER.requirement_id: ("sensation", "contributing_factor", "activity"),
}


def _evidence_ids(rule, package):
    fields = package["fields"]
    return list(dict.fromkeys(
        identifier for name in RULE_FIELDS[rule.requirement_id] for identifier in fields[name]["evidence_ids"]
    ))


def _requirement(rule, case, package, *, adapted_from=None):
    result = {
        "id": rule.requirement_id, "target": package["fields"]["location"]["value"],
        "module": rule.module, "parameter": rule.parameter, "direction": DIRECTIONS[rule.delta],
        "design_goal": rule.goal, "reason": rule.reason, "rule_id": rule.rule_id,
        "evidence_ids": _evidence_ids(rule, package),
        "evidence_fields": list(RULE_FIELDS[rule.requirement_id]),
        "origin": "reconciled" if rule is LINER else "direct", "status": "proposed",
        "uncertainty": list(package["reliability"].get("reasons", [])),
        "activity": case["task"], "configuration": case["configuration"], "side": case["side"],
    }
    if adapted_from:
        result["adapted_from"] = adapted_from
    return result


def formulate(case, package, retrieval):
    """Adapt compatible history or derive the two-scope draft from current facts."""
    match = retrieval.get("best_match")
    history = {item["id"]: item for item in (match or {}).get("requirements", [])
               if isinstance(item, dict) and "id" in item}
    changes = []
    requirements = []
    for rule in (STRAP, CUSHION):
        previous = history.get(rule.requirement_id)
        adapted = None
        if match and previous:
            compatible = (previous.get("module"), previous.get("parameter"), previous.get("direction")) == (
                rule.module, rule.parameter, DIRECTIONS[rule.delta])
            action = "retained" if compatible and not retrieval.get("differences") else "adapted"
            adapted = {"run_id": match["run_id"], "requirement_id": previous["id"], "action": action}
            changes.append({"id": rule.requirement_id, "action": action})
        elif match:
            changes.append({"id": rule.requirement_id, "action": "added_from_current_evidence"})
        requirements.append(_requirement(rule, case, package, adapted_from=adapted))
    changes.extend({"id": identifier, "action": "excluded_from_initial_draft"} for identifier in history
                   if identifier not in {STRAP.requirement_id, CUSHION.requirement_id})
    return requirements, {
        "route": "matched" if match else "unmatched",
        "source_run_id": match["run_id"] if match else None,
        "differences": retrieval.get("differences", []), "adaptation": changes,
    }


def draft_issues(requirements, package, evidence):
    expected_ids = {item["id"] for item in evidence}
    issues, seen = [], set()
    if not requirements:
        return ["The draft contains no requirements."]
    for requirement in requirements:
        identifier = requirement.get("id")
        rule = BY_ID.get(identifier)
        if rule is None or identifier in seen:
            issues.append(f"Unknown or duplicate requirement: {identifier}.")
            continue
        seen.add(identifier)
        if (requirement.get("module"), requirement.get("parameter"), requirement.get("direction"),
                requirement.get("design_goal"), requirement.get("rule_id")) != (
                rule.module, rule.parameter, DIRECTIONS[rule.delta], rule.goal, rule.rule_id):
            issues.append(f"Incomplete or unsupported adjustment: {identifier}.")
        linked = set(requirement.get("evidence_ids", []))
        expected = set(_evidence_ids(rule, package))
        if not linked or linked != expected or not linked <= expected_ids:
            issues.append(f"Missing or invalid linked evidence: {identifier}.")
    return issues


def rebuild_draft(case, package, draft, model):
    """Reconstruct exactly the changes selected by the finite-domain solver."""
    existing = {item["id"]: item for item in draft}
    return [
        existing.get(rule.requirement_id) or _requirement(rule, case, package)
        for rule in RULES if model[rule.parameter] == rule.delta
    ]

