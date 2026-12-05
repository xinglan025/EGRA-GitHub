"""Formulation and reconciliation for the documented ordinal brace domain."""
from dataclasses import dataclass
from functools import lru_cache
import re

from .context import DIRECTIONS, product_boundary
from .evidence import build_event_package, expected_event_semantics, grounding_issues
from .evidence_contract import build_evidence_contract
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
    engineering_relation: str


STRAP = Rule("REQ-STRAP", "strap", "strap_preload", -1, "D1_CONTACT_RELIEF",
             "Relieve localized medial pressure", "Grounded strap pressure activates D1.",
             "For grounded medial strap pressure, reduce strap preload to relieve local compression.")
CUSHION = Rule("REQ-CUSHION", "cushion", "cushion_contact_area", 1, "D2_CONTACT_AREA",
               "Distribute focal contact load", "Grounded medial contact pressure activates D2.",
               "For grounded medial contact pressure, increase the contact area of the cushion at that interface to distribute the load.")
LINER = Rule("REQ-LINER", "liner", "liner_retention", 1, "D4_RETENTION_COMPENSATION",
             "Preserve brace retention", "D3 requires stability and D4 compensates for reduced preload.",
             "With a migration prior and reduced strap preload, increase liner retention to preserve stability.")
RULES = (STRAP, CUSHION, LINER)
BY_ID = {rule.requirement_id: rule for rule in RULES}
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


def formulate(case, package, retrieval, *, boundary=None, use_individual_limits=True):
    """Form the initial C2 catalogue within the installed contact region and adjustment domain."""
    if boundary is None:
        boundary = product_boundary(case, {"location": package["fields"]["location"]["value"]})
    match = retrieval.get("best_match")
    history = {item["id"]: item for item in (match or {}).get("requirements", [])
               if isinstance(item, dict) and "id" in item}
    changes = []
    requirements = []
    exclusions = {}
    limits = case.get("participant", {}).get("allowed_directions", {}) if use_individual_limits else {}
    for rule in (STRAP, CUSHION):
        module = boundary["modules"][rule.module]
        if (rule.module not in boundary["relevant_modules"] or not module["installed"]
                or not module["adjustable"] or module["parameter"] != rule.parameter
                or DIRECTIONS[rule.delta] not in module["directions"]):
            exclusions[rule.requirement_id] = "The current product boundary does not offer this adjustment."
            continue
        if rule.parameter in limits and DIRECTIONS[rule.delta] not in limits[rule.parameter]:
            exclusions[rule.requirement_id] = "The participant's allowed directions exclude this adjustment."
            continue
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
    offered = {item["id"] for item in requirements}
    changes.extend({"id": identifier, "action": "excluded_from_initial_draft"} for identifier in history
                   if identifier not in offered)
    return requirements, {
        "route": "matched" if match else "unmatched",
        "source_run_id": match["run_id"] if match else None,
        "differences": retrieval.get("differences", []), "adaptation": changes,
        **({"boundary_exclusions": exclusions} if exclusions else {}),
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
    if version >= 5:
        required.add(LINER.rule_id)
        required.update(item["rule_id"] for item in run["drafts"][0]["requirements"])
    else:
        required.update(rule.rule_id for rule in RULES)
    if version >= 2:
        required.update(f"DRAFT_{rule.parameter.upper()}" for rule in RULES)
        last = run["validation_steps"][-1]
        if last["status"] != "VALID" or last["solver_status"] != "sat" or last["constraints"] != trace:
            return False
        if version >= 5 and (last["next_action"] != "finalize" or last["conflicts"] or last["reason"] != solver["message"]):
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
    if version >= 2 and (run["context"]["product_boundary"]["modules"] != boundary["modules"]
                         or run["event_package"] != package):
        return False
    if version >= 3 and run["evidence_contract"] != build_evidence_contract(
            case, analysis, package, schema_version={3: 1, 4: 2, 5: 3}[version]):
        return False
    if version >= 4 and run["review_required"] is not run["evidence_contract"]["reliability"]["review_required"]:
        return False
    if version >= 3 and run["context"] != {"participant_prior": case["participant"],
                                           "case_match": run["retrieval"], "product_boundary": boundary}:
        return False
    if version >= 5:
        selected = {item["id"] for item in run["drafts"][0]["requirements"]}
        if not selected or not selected <= {STRAP.requirement_id, CUSHION.requirement_id}:
            return False
        if STRAP.requirement_id in selected and case["participant"]["prior_migration"]:
            selected.add(LINER.requirement_id)
        expected = [rule for rule in RULES if rule.requirement_id in selected]
    else:
        expected = RULES if case["participant"]["prior_migration"] else (STRAP, CUSHION)
    model = run["solver"]["model"]
    deltas = {rule.parameter: rule.delta if rule in expected else 0 for rule in RULES}
    if model != deltas or any(type(value) is not int for value in model.values()):
        return False
    requirements = run["requirements"]
    by_id = {item["id"]: item for item in requirements}
    if len(by_id) != len(requirements) or set(by_id) != {rule.requirement_id for rule in expected}:
        return False
    if version >= 5:
        from .constraints import BraceConstraints
        validator = BraceConstraints(case, boundary, requirements)
        if not validator.verifies_assignment(model, run["constraints"], include_draft=True):
            return False
    # The original serializer attached the union of relevant evidence and had no design_goal field.
    return (all(boundary["modules"][rule.module]["adjustable"] and by_id[rule.requirement_id]["status"] == "validated"
                for rule in expected)
            and not draft_issues(requirements, package, analysis["evidence"], legacy=version == 1))


@lru_cache(maxsize=1)
def _installed_assets():
    # The skill runtime imports the rule catalogue in this module.
    from .agent_runtime import asset_hashes
    return asset_hashes()


def _calls_by_draft(execution, drafts):
    """Partition ordered attempts by checkpoint, allowing a correction before acceptance."""
    calls, count = execution["skill_calls"], execution["llm_calls"]
    if not isinstance(calls, list) or type(count) is not int or count != len(calls):
        raise ValueError("Incomplete model request count.")
    if execution["provider"] == "offline":
        if count or execution["model"] is not None:
            raise ValueError("Offline execution cannot have a model receipt.")
        return [[] for _ in drafts]
    if (not 1 <= count <= 5 or not isinstance(execution["provider"], str) or not execution["provider"].strip()
            or not isinstance(execution["model"], str) or not execution["model"].strip()):
        raise ValueError("Invalid model execution identity or budget.")
    groups = [[] for _ in drafts]
    revision = 0
    for number, call in enumerate(calls, 1):
        if (revision >= len(drafts) or type(call["number"]) is not int or call["number"] != number
                or type(call["source_draft_version"]) is not int or call["source_draft_version"] != revision
                or not re.fullmatch("[0-9a-f]{64}", call["request_sha256"])):
            raise ValueError("Model attempt does not belong to this checkpoint.")
        receipt = call.get("receipt", {})
        if (not isinstance(receipt, dict) or receipt.get("channel", execution["provider"]) != execution["provider"]
                or receipt.get("requested_model", execution["model"]) != execution["model"]):
            raise ValueError("Inconsistent provider receipt.")
        groups[revision].append(call)
        if call["outcome"] == "accepted" and receipt:
            revision += 1
        elif call["outcome"] != "invalid_output" or not call["error"].strip():
            raise ValueError("No accepted model answer.")
    if revision != len(drafts):
        raise ValueError("Missing accepted answer for a recorded draft.")
    return groups


def _replay_skill(run, skill, candidates, calls, hashes):
    from .agent_runtime import request_sha256, skill_request
    from .agent_skills import apply_skill, prepare_skill, skill_messages
    payload = prepare_skill(skill, run, run["evidence_contract"], candidates)
    same_prompt = all(hashes[name] == _installed_assets()[name]
                      for name in ("agent.md", "skills.schema.json", skill + ".md"))
    messages = skill_messages(skill, payload) if same_prompt else None
    correction = None
    for call in calls:
        if (call["skill"] != skill or (same_prompt and
                call["request_sha256"] != request_sha256(skill_request(messages, correction)))):
            raise ValueError("The recorded model request does not match this draft and evidence.")
        correction = call.get("error")
    return apply_skill(skill, payload, calls[-1]["response"], candidates)


def _matching_optimum(run, previous_draft):
    optimum = run["reconciliation"]
    if optimum["status"] != "sat" or optimum["unsat_core"] or optimum["model"] != run["solver"]["model"]:
        return False

    if run["workflow_version"] >= 5:
        from .constraints import BraceConstraints, soft_targets
        draft = {item["parameter"]: DELTAS[item["direction"]] for item in previous_draft}
        priorities = soft_targets(draft, run["case"]["participant"])
        for target in priorities:
            target["satisfied"] = optimum["model"][target["parameter"]] == target["target"]
        if optimum["objective"] != {"ordering": "lexicographic", "priorities": priorities}:
            return False
        previous = BraceConstraints(run["case"], run["context"]["product_boundary"], previous_draft)
        return previous.verifies_assignment(optimum["model"], optimum["trace"], include_draft=False)

    def rules(trace):
        return {item["id"]: (item["kind"], item["expression"]) for item in trace}

    expected = rules(item for item in run["constraints"] if not item["id"].startswith("DRAFT_"))
    return (len(optimum["trace"]) == len(expected) and rules(optimum["trace"]) == expected
            and all(row["satisfied"] is True for row in optimum["trace"]))


def _draft_checkpoints(run):
    """Follow recorded shared validations through recovery or reconciliation to final persistence."""
    from .agent_runtime import WORKFLOW
    execution, limits = run["execution"], WORKFLOW["limits"]
    pipeline = WORKFLOW["pipeline"]
    expected_stages = list(pipeline)
    conflicts = {}
    plans = []
    for step in run["validation_steps"][:-1]:
        if step["status"] == "RECOVER" and step["draft_version"] is None:
            if run["workflow_version"] >= 5:
                plan = step["recovery_plan"]
                available = WORKFLOW["recovery_actions"][plan["checkpoint"]][plan["category"]]
                if (plan["action"] != step["next_action"] or plan["action"] not in available
                        or plan["source"] not in ("workflow_memory", "built_in")):
                    raise ValueError("The recovery checkpoint must name the applicable action that was executed.")
                plans.append(plan)
            expected_stages.extend(["recover", *pipeline[pipeline.index("localize"):]])
        elif step["status"] == "RECONCILE" and step["solver_status"] == "unsat" and step["conflicts"]:
            if not set(step["conflicts"]) <= {item["id"] for item in step["constraints"]}:
                raise ValueError("Draft conflicts must refer to tested constraints.")
            if run["workflow_version"] >= 5 and (step["next_action"] != "reconcile" or
                    set(step["conflicts"]) != {row["id"] for row in step["constraints"] if row["satisfied"] is False}):
                raise ValueError("The reconciliation checkpoint must identify the solver conflict and action.")
            conflicts[step["draft_version"]] = step
            expected_stages.extend(["reconcile", "validate"])
        else:
            raise ValueError("Unexpected pre-final validation.")
    stages = run["stages"]
    if run["workflow_version"] >= 5:
        attempts = [{key: attempt[key] for key in ("checkpoint", "category", "action", "source")}
                    for attempt in run["recovery_attempts"]]
        if attempts != plans:
            raise ValueError("Executed recovery attempts differ from their validated plans.")
    if ([s["name"] for s in stages] != [*expected_stages, "persist"]
            or len(run["drafts"]) != len(conflicts) + 1 or bool(conflicts) != bool(run["reconciliation"])):
        raise ValueError("Stages are inconsistent with the draft checkpoints.")
    last_status = {s["name"]: s["status"] for s in stages}
    if any(status != "completed" for status in last_status.values()):
        raise ValueError("The last attempt at each necessary stage must have completed.")
    counts = {"agent_steps": sum(s["name"] in ("formulate", "validate", "reconcile", "recover")
                                 and (run["workflow_version"] < 5 or s["status"] != "skipped") for s in stages),
              "reconciliation_cycles": expected_stages.count("reconcile"),
              "recovery_cycles": expected_stages.count("recover") + sum(
                  call["outcome"] == "invalid_output" for call in execution["skill_calls"]),
              "llm_calls": len(execution["skill_calls"])}
    for name, count in counts.items():
        maximum = execution["max_" + name]
        if (type(execution[name]) is not int or execution[name] != count or type(maximum) is not int
                or not count <= maximum <= limits[name]):
            raise ValueError("Execution counters are inconsistent with the recorded trace.")
    return conflicts


def _v3_drafts_match(run, package):
    """Replay archive projections against their inputs without a provider, solver or database call."""
    from .agent_skills import formulation_adaptation
    drafts, execution = run["drafts"], run["execution"]
    calls = _calls_by_draft(execution, drafts)
    hashes = execution["asset_sha256"]
    if not all(re.fullmatch("[0-9a-f]{64}", hashes[k]) for k in ("agent.md", "skills.schema.json",
                                                                 "formulation.md", "reconciliation.md")):
        return False
    conflicts = _draft_checkpoints(run)
    candidates, formulation = formulate(run["case"], package, run["retrieval"], boundary=run["context"]["product_boundary"],
                                        use_individual_limits=run["workflow_version"] >= 5)
    for index, (draft, attempts) in enumerate(zip(drafts, calls)):
        skill = "reconciliation" if index else "formulation"
        if draft["kind"] != ("reconciled" if index else "initial") or draft["version"] != index + 1:
            return False
        checkpoint = run
        if index:
            if not _matching_optimum(run, drafts[index - 1]["requirements"]):
                return False
            candidates = rebuild_draft(run["case"], package, drafts[index - 1]["requirements"],
                                       run["reconciliation"]["model"])
            checkpoint = {**run, "drafts": drafts[:index], "validation_steps": [conflicts[index]]}
        if attempts:
            candidates = _replay_skill(checkpoint, skill, candidates, attempts, hashes)
            if not index:
                formulation["adaptation"] = formulation_adaptation(attempts[-1]["response"])
        if candidates != draft["requirements"]:
            return False
    return formulation == run["formulation"]


def is_confirmable_snapshot(run):
    """Check the stored decision and its supporting evidence before adding retrieval memory."""
    try:
        version = run.get("workflow_version", 1)
        if type(version) is not int or version not in (1, 2, 3, 4, 5) or run["status"] != "VALID":
            return False
        if version < 3 and ("evidence_contract" in run or "skill_calls" in (run.get("execution") or {})):
            return False
        case, analysis = run["case"], run["analysis"]
        if run["source_kind"] != "synthetic" or case["source_kind"] != "synthetic" or run["case_id"] != case["case_id"]:
            return False
        # Older snapshots predate temporal scope and may link genuine literals
        # from a historical or resolved complaint.
        current_report, _ = extract_report(case["raw_text"], case["side"], legacy_activity=version < 5)
        expected = expected_event_semantics(case.get("task"), legacy_policy=version < 5)
        if (any(value is None or current_report[field] != value for field, value in expected.items())
                or current_report["reported_side"] not in (None, case["side"])):
            return False
        package = build_event_package(case, analysis)
        return (not grounding_issues(case, package, legacy_policy=version < 5)
                and _complete_validation_trace(run, version)
                and _confirmed_adjustments_match(run, package, version)
                and (version < 3 or _v3_drafts_match(run, package)))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        # Imported historical JSON may have missing fields or fields of the wrong type.
        return False


def snapshot_status(run):
    """Display the stored outcome, subject to the same validation as confirmation."""
    status = run.get("status") if isinstance(run, dict) else None
    if status == "VALID":
        return "VALID" if is_confirmable_snapshot(run) else "UNVERIFIED"
    return status if status in ("UNRESOLVED", "RECOVER", "NO_DISCOMFORT") else "UNVERIFIED"

