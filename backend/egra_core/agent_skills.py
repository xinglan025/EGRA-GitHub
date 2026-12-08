"""Constrain model decisions to recorded event evidence, case history and solver actions."""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from .context import participant_design_prior
from .requirements import DELTAS, RULES


ASSETS = Path(__file__).with_name("agent_assets")
SKILLS = ("formulation", "reconciliation")
ACTION = ("module", "parameter", "direction")
ACTION_FIELDS = ("id", "target", "design_goal", *ACTION)
CANDIDATE_FIELDS = (*ACTION_FIELDS, "rule_id", "evidence_fields", "evidence_ids")
DIFFERENCE_FIELDS = {
    "task", "side", "event.location", "event.sensation", "event.activity", "event.factor", "event.trigger_phase",
    "participant.prior_migration", "product.liner_adjustable", "product.installed_modules",
}
DESIGN_DIFFERENCES = {"event.severity", "participant.allowed_directions", "participant.preferred_directions"}


def _pick(record, keys):
    return {key: deepcopy(record[key]) for key in keys if key in record}


def _catalog(items):
    catalog = {item["id"]: item for item in items}
    if len(catalog) != len(items):
        raise ValueError("Duplicate requirement in the source catalogue.")
    return catalog


def _event(contract):
    event = _pick(contract, ("schema_version", "source_kind"))
    if contract.get("source_kind") == "synthetic":
        event["raw_text"] = contract["raw_text"]
    event["boundary"] = _pick(contract["boundary"], ("start_s", "end_s", "evidence_ids"))
    event["fields"] = {name: _pick(field, ("value", "evidence_ids", "context_refs"))
                       for name, field in contract["fields"].items()}
    context = contract["context"]
    event["context"] = _pick(context, ("task", "configuration", "side"))
    for name in ("activity", "reported_side"):
        if name in context:
            event["context"][name] = _pick(context[name], ("value", "evidence_ids"))
    event["reliability"] = _pick(contract["reliability"], ("consistency", "risk", "reasons", "paper_risk"))
    if contract["schema_version"] >= 2:
        event["reliability"].update(_pick(contract["reliability"], ("review_required", "physiology_confidence_threshold")))
    if contract["schema_version"] >= 3:
        event["reliability"].update(_pick(contract["reliability"], ("facial_quality",)))
    observation_fields = ("modality", "field", "quote", "start", "end", "normalized", "start_s", "end_s",
                          "level", "severity", "confidence", "available", "pspi", "time_s", "quality", "method")
    event["observations"] = {key: _pick(value, observation_fields) if value is not None else None
                             for key, value in contract["observations"].items()}
    face = contract["observations"].get("FACE_PSPI")
    if face and "representative_frame" in face:
        frame = face["representative_frame"]
        event["observations"]["FACE_PSPI"]["representative_frame"] = (
            _pick(frame, ("media_slot", "kind", "time_s")) if frame is not None else None)
    return event


def _case_match(retrieval, version, current_prior):
    match = retrieval.get("best_match") if retrieval.get("status") == "matched" else None
    if not match:
        return {"status": "unmatched", "requirements": [], "differences": []}
    # The local source ID binds the returned draft to storage; it is omitted from the model message.
    supported = DIFFERENCE_FIELDS | DESIGN_DIFFERENCES if version >= 5 else DIFFERENCE_FIELDS
    result = {"status": "matched", "source_run_id": match["run_id"], "score": match.get("score"),
              "requirements": [_pick(item, ACTION_FIELDS) for item in match.get("requirements", [])],
              "differences": []}
    if version >= 5:
        historical_prior = participant_design_prior(match.get("participant") or {})
        semantics = match.get("semantics") or {}
        fields = _pick(semantics, ("location", "sensation", "severity", "trigger_phase"))
        if "factor" in semantics:
            fields["contributing_factor"] = semantics["factor"]
        result["recorded_context"] = {
            **_pick(match, ("task", "side", "configuration")),
            "event_fields": fields,
            "participant_prior": historical_prior,
            "product": _pick(match.get("product") or {}, ("installed_modules", "liner_adjustable")),
        }
    for diff in retrieval.get("differences", []):
        name = diff.get("field", "")
        if name not in supported:
            continue
        if version >= 5 and name.startswith("participant."):
            key = name.removeprefix("participant.")
            current, historical = current_prior.get(key), historical_prior.get(key)
            if current != historical:
                result["differences"].append({"field": name, "current": current, "historical": historical})
        else:
            result["differences"].append(_pick(diff, ("field", "current", "historical")))
    return result


def _product(boundary, candidates):
    product = _pick(boundary, ("product_model", "configuration", "side", "location", "relevant_modules"))
    product["modules"] = {key: _pick(module, ("installed", "adjustable", "parameter", "directions"))
                          for key, module in boundary["modules"].items()}
    product["constraints"] = [_pick(item, ("id", "kind", "description")) for item in boundary["constraints"]]
    applicable = {item["rule_id"] for item in candidates}
    product["design_rules"] = {rule.rule_id: rule.engineering_relation for rule in RULES if rule.rule_id in applicable}
    return product


def _solver_basis(run, candidates):
    outcome = run.get("reconciliation") or {}
    model = outcome.get("model")
    if outcome.get("status") != "sat" or not isinstance(model, dict) or not run["drafts"]:
        raise ValueError("Reconciliation requires a feasible solver result and a versioned draft.")
    assignments = {item["parameter"]: DELTAS[item["direction"]] for item in candidates}
    if (any(type(value) is not int or value not in (-1, 0, 1) for value in model.values())
            or assignments != {name: value for name, value in model.items() if value}):
        raise ValueError("The candidate actions must represent the complete solver model.")
    previous = run["drafts"][-1]
    steps = run.get("validation_steps") or []
    version = run.get("workflow_version", 4)
    trace_fields = ("id", "kind", "label", "expression")
    if version >= 5:
        trace_fields += ("active", "constrained_parameters", "context_refs", "evidence_ids")
    constraints = [_pick(item, trace_fields) for item in outcome["trace"] if item.get("satisfied") is True]
    action_constraints = {}
    for identifier, item in {**_catalog(previous["requirements"]), **_catalog(candidates)}.items():
        if version >= 5:
            action_constraints[identifier] = [
                row["id"] for row in constraints if row["id"] != "H_DOMAIN" and row.get("active") is True
                and item["parameter"] in row.get("constrained_parameters", ())
            ]
        else:
            parameter = re.compile(r"\b" + re.escape(item["parameter"]) + r"\b")
            action_constraints[identifier] = [row["id"] for row in constraints if row["id"] != "H_DOMAIN"
                                              and (row["id"] == item["rule_id"] or parameter.search(row.get("expression", "")))]
    previous_fields = (*CANDIDATE_FIELDS, "reason", "uncertainty") if version >= 5 else CANDIDATE_FIELDS
    basis = {"source_draft_version": previous["version"],
            "previous_draft": [_pick(item, previous_fields)
                               for item in previous["requirements"]],
            "draft_conflicts": list(steps[-1].get("conflicts", [])) if steps else [],
            "model": dict(model), "constraints": constraints, "action_constraints": action_constraints}
    if outcome.get("objective"):
        objective = outcome["objective"]
        basis["objective"] = {"ordering": objective["ordering"],
                              "priorities": [_pick(row, ("id", "parameter", "target", "satisfied"))
                                             for row in objective["priorities"]]}
    return basis


def prepare_skill(skill, run, event_contract, candidate_requirements):
    """Prepare four analysis inputs and the tool facts needed by the active skill."""
    if skill not in SKILLS:
        raise ValueError("Unknown requirement skill.")
    _catalog(candidate_requirements)
    context = run["context"]
    version = run.get("workflow_version", 4)
    participant = context["participant_prior"]
    prior = participant_design_prior(participant) if version >= 5 else _pick(participant, ("prior_migration",))
    payload = {"event": _event(event_contract),
               "participant_prior": prior, "case_match": _case_match(context["case_match"], version, prior),
               "product_boundary": _product(context["product_boundary"], candidate_requirements),
               "candidates": [_pick(item, CANDIDATE_FIELDS) for item in candidate_requirements]}
    if skill == "reconciliation":
        payload["solver"] = _solver_basis(run, candidate_requirements)
    return payload


@lru_cache(maxsize=2)
def _skill_definition(skill):
    if skill not in SKILLS:
        raise ValueError("Unknown requirement skill.")
    schema = json.loads((ASSETS / "skills.schema.json").read_text(encoding="utf-8"))
    branch = next(branch for branch in schema["oneOf"] if branch["properties"]["skill"]["const"] == skill)
    instructions = "\n\n".join((ASSETS / name).read_text(encoding="utf-8").strip()
                               for name in ("agent.md", skill + ".md"))
    return instructions, Draft202012Validator(branch)


def skill_messages(skill, payload):
    instructions, validator = _skill_definition(skill)
    public_match = {key: value for key, value in payload["case_match"].items() if key != "source_run_id"}
    outgoing = {**payload, "case_match": public_match}
    return [{"role": "system", "content": instructions + "\n\nOutput schema\n" + json.dumps(validator.schema)},
            {"role": "user", "content": json.dumps(outgoing, ensure_ascii=False, allow_nan=False)}]


def _decisions_by_id(decisions, id_key, required):
    indexed = {row[id_key]: row for row in decisions}
    if len(indexed) != len(decisions) or set(indexed) != set(required):
        raise ValueError(f"Each supplied {id_key} must be accounted for exactly once.")
    return indexed


def _action(requirement):
    return tuple(requirement.get(key) for key in ACTION)


class NoSupportedCandidate(ValueError):
    """Every candidate was explicitly excluded in a valid formulation response."""


def _history_sources(match, history, selected):
    sources = {}
    previous = _catalog(match["requirements"])
    for identifier, item in _decisions_by_id(history, "requirement_id", previous).items():
        decision, candidate = item["disposition"], item["candidate_id"]
        cited = set(item.get("difference_fields", []))
        if not cited <= {diff["field"] for diff in match["differences"]}:
            raise ValueError("Historical difference_fields must refer to recorded differences for this match.")
        if decision == "excluded":
            if candidate is not None:
                raise ValueError("An excluded historical requirement cannot be attached to a candidate.")
            continue
        if candidate not in selected or candidate in sources:
            raise ValueError("Historical adaptation requires one distinct selected requirement.")
        old, new = previous[identifier], selected[candidate]
        same_action = _action(old) == _action(new)
        if "recorded_context" in match:
            same_action = same_action and all(old.get(key) in (None, new[key]) for key in ("target", "design_goal"))
            if decision == "adapted" and same_action and not cited:
                raise ValueError("An unchanged action and goal require difference_fields explaining the adaptation.")
        if decision == "retained" and not same_action:
            raise ValueError("A changed historical action cannot be marked retained.")
        if decision == "adapted" and same_action and not match["differences"]:
            raise ValueError("Adaptation must identify a changed action or case difference.")
        sources[candidate] = {"run_id": match["source_run_id"], "requirement_id": identifier, "action": decision}
    return sources


def formulation_adaptation(reply):
    """Summarize the validated model dispositions for the existing formulation trace."""
    history = reply["history"]
    changes = [{"id": row["candidate_id"] or row["requirement_id"], "historical_id": row["requirement_id"],
                "action": row["disposition"] if row["candidate_id"] else "excluded_from_initial_draft",
                "reason": row["reason"],
                **_pick(row, ("difference_fields",))} for row in history]
    traced = {row["candidate_id"] for row in history}
    for decision in reply["decisions"]:
        identifier = decision["candidate_id"]
        if identifier not in traced:
            action = "added_from_current_evidence" if decision["disposition"] == "select" else "candidate_excluded"
            changes.append({"id": identifier, "action": action, "reason": decision["reason"]})
    return changes


def _check_evidence(item, decision, event, included):
    available = {key for key, value in event["observations"].items() if value is not None}
    field_bindings = {**event["fields"], **{k: event["context"][k] for k in ("activity",) if k in event["context"]}}
    references = {ref for name in item["evidence_fields"] for ref in field_bindings[name]["evidence_ids"]}
    cited = set(decision["evidence_ids"])
    if not cited <= available & references or (included and (not cited or cited != references)):
        raise ValueError(f"{item['id']} evidence_ids must use its field bindings: {sorted(references)}.")
    reasons = set(event["reliability"].get("reasons", []))
    uncertainty = set(decision["uncertainty"])
    if not uncertainty <= reasons or (included and uncertainty != reasons):
        raise ValueError(f"{item['id']} uncertainty must reflect the current event's recorded qualifications.")


def _changes(solver, previous, current, decisions, version):
    if version != solver["source_draft_version"]:
        raise ValueError("Reconciliation cites a stale draft version.")
    for identifier, decision in decisions.items():
        old, new = previous.get(identifier), current.get(identifier)
        if old and new:
            change = "preserved" if _action(old) == _action(new) else "revised"
        else:
            change = "added" if new else "removed"
        if change != decision["change"]:
            raise ValueError("Reconciliation must describe the actual solver-backed change.")
        applicable = set(solver["action_constraints"][identifier])
        if not set(decision["constraint_ids"]) <= applicable:
            raise ValueError(f"{identifier} constraint_ids must cite its action_constraints: {sorted(applicable)}.")


def apply_skill(skill, payload, reply, candidate_requirements):
    """Validate schema, choice coverage and provenance before building a new draft."""
    _, validator = _skill_definition(skill)
    error = next(validator.iter_errors(reply), None)
    if error:
        raise ValueError(f"Invalid {skill} response at {error.json_path} ({error.validator}).")
    current = _catalog(candidate_requirements)
    if payload["candidates"] != [_pick(item, CANDIDATE_FIELDS) for item in candidate_requirements]:
        raise ValueError("The candidate catalogue has changed since the skill request.")
    previous = _catalog(payload["solver"]["previous_draft"]) if skill == "reconciliation" else {}
    decisions = _decisions_by_id(reply["decisions"], "candidate_id", previous.keys() | current.keys())
    if skill == "formulation":
        selected = {key: item for key, item in current.items() if decisions[key]["disposition"] == "select"}
        sources = _history_sources(payload["case_match"], reply["history"], selected)
    else:
        selected = current
        _changes(payload["solver"], previous, current, decisions, reply["source_draft_version"])
    for identifier, decision in decisions.items():
        _check_evidence(current.get(identifier) or previous[identifier], decision, payload["event"], identifier in selected)
    if skill == "formulation" and not selected:
        raise NoSupportedCandidate("The model excluded every candidate after reviewing the current evidence.")
    result = []
    for identifier, item in selected.items():
        decision = decisions[identifier]
        proposal = {**deepcopy(item), **_pick(decision, ("reason", "uncertainty", "evidence_ids"))}
        if skill == "formulation":
            proposal.pop("adapted_from", None)
            if identifier in sources:
                proposal["adapted_from"] = sources[identifier]
        else:
            proposal["reconciliation_basis"] = {
                "source_draft_version": reply["source_draft_version"], **_pick(decision, ("change", "constraint_ids"))}
        result.append(proposal)
    return result
