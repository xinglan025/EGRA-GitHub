"""Formulation and reconciliation for the documented ordinal brace domain."""
from dataclasses import dataclass

from .context import product_boundary
from .evidence import EXPECTED_SEMANTICS, build_event_package, grounding_issues
from .report_semantics import extract_report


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


def draft_issues(requirements, package, evidence, *, legacy=False):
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
        context = package["context"]
        fields = {"module": rule.module, "parameter": rule.parameter, "direction": DIRECTIONS[rule.delta],
                  "rule_id": rule.rule_id, "target": package["fields"]["location"]["value"],
                  "origin": "reconciled" if rule is LINER else "direct", "configuration": context["configuration"],
                  "side": context["side"], "activity": context["task"]}
        if not legacy:
            fields["design_goal"] = rule.goal
        if any(requirement.get(key) != value for key, value in fields.items()):
            issues.append(f"Incomplete or unsupported adjustment: {identifier}.")
        linked = set(requirement.get("evidence_ids", []))
        expected = set(_evidence_ids(rule, package))
        if not expected or not expected <= linked <= expected_ids or (not legacy and expected != linked):
            issues.append(f"Missing or invalid linked evidence: {identifier}.")
    return issues


def rebuild_draft(case, package, draft, model):
    """Reconstruct exactly the changes selected by the finite-domain solver."""
    existing = {item["id"]: item for item in draft}
    return [
        existing.get(rule.requirement_id) or _requirement(rule, case, package)
        for rule in RULES if model[rule.parameter] == rule.delta
    ]


def _complete_validation_trace(run, version):
    solver, trace = run["solver"], run["constraints"]
    if solver["status"] != "sat" or solver["unsat_core"] or solver["trace"] != trace:
        return False
    required = {"H_DOMAIN", "E_CONTACT", "E_MIGRATION", "E_ADJUSTABLE",
                "D3_STABILIZATION", "H_FIXED_LINER", "D5_NO_UNNEEDED_CHANGE"}
    required.update(rule.rule_id for rule in RULES)
    if version == 2:
        required.update(f"DRAFT_{rule.parameter.upper()}" for rule in RULES)
        last = run["validation_steps"][-1]
        if last["status"] != "VALID" or last["solver_status"] != "sat" or last["constraints"] != trace:
            return False
        drafts = run["drafts"]
        if not drafts or last["draft_version"] != len(drafts) or drafts[-1]["version"] != last["draft_version"]:
            return False
        validated_draft = [{**item, "status": "validated"} for item in drafts[-1]["requirements"]]
        if validated_draft != run["requirements"]:
            return False
    identifiers = {item["id"] for item in trace}
    validations = [stage for stage in run["stages"] if stage["name"] == "validate"]
    return (bool(validations) and validations[-1]["status"] == "completed"
            and len(identifiers) == len(trace) and required <= identifiers
            and all(item["satisfied"] is True for item in trace))


def _confirmed_adjustments_match(run, package, version):
    case, analysis = run["case"], run["analysis"]
    boundary = product_boundary(case, analysis["semantics"])
    if version == 2 and (run["context"]["product_boundary"]["modules"] != boundary["modules"]
                         or run["event_package"] != package):
        return False
    expected = RULES if case["participant"]["prior_migration"] else (STRAP, CUSHION)
    model = run["solver"]["model"]
    deltas = {rule.parameter: rule.delta if rule in expected else 0 for rule in RULES}
    if model != deltas or any(type(value) is not int for value in model.values()):
        return False
    requirements = run["requirements"]
    by_id = {item["id"]: item for item in requirements}
    if len(by_id) != len(requirements) or set(by_id) != {rule.requirement_id for rule in expected}:
        return False
    # The original serializer attached the union of relevant evidence and had no design_goal field.
    return (all(boundary["modules"][rule.module]["adjustable"] and by_id[rule.requirement_id]["status"] == "validated"
                for rule in expected)
            and not draft_issues(requirements, package, analysis["evidence"], legacy=version == 1))


def is_confirmable_snapshot(run):
    """Check the stored decision and its supporting evidence before adding retrieval memory."""
    try:
        version = run.get("workflow_version", 1)
        if type(version) is not int or version not in (1, 2) or run["status"] != "VALID":
            return False
        case, analysis = run["case"], run["analysis"]
        if run["source_kind"] != "synthetic" or case["source_kind"] != "synthetic" or run["case_id"] != case["case_id"]:
            return False
        # Older snapshots predate temporal scope and may link genuine literals
        # from a historical or resolved complaint.
        current_report, _ = extract_report(case["raw_text"], case["side"])
        if (any(current_report[field] != value for field, value in EXPECTED_SEMANTICS.items())
                or current_report["reported_side"] not in (None, case["side"])):
            return False
        package = build_event_package(case, analysis)
        return (not grounding_issues(case, package) and _complete_validation_trace(run, version)
                and _confirmed_adjustments_match(run, package, version))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        # Imported historical JSON may have missing fields or fields of the wrong type.
        return False


def snapshot_status(run):
    """Display the stored outcome, subject to the same validation as confirmation."""
    status = run.get("status") if isinstance(run, dict) else None
    if status == "VALID":
        return "VALID" if is_confirmable_snapshot(run) else "UNVERIFIED"
    return status if status in ("UNRESOLVED", "RECOVER", "NO_DISCOMFORT") else "UNVERIFIED"

