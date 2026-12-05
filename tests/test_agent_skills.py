"""The model consumes measured facts and proposes a traceable, bounded decision."""
from copy import deepcopy
import importlib
import json

import pytest


def skills():
    try:
        return importlib.import_module("egra_core.agent_skills")
    except ModuleNotFoundError as exc:
        pytest.fail(f"The callable skills must be installed: {exc}")


def candidate(key, direction="decrease"):
    return {"id": key, "target": "contact region", "module": key.lower(),
            "parameter": f"setting_{key}", "direction": direction, "design_goal": f"Goal {key}",
            "rule_id": f"RULE_{key}", "evidence_fields": ["sensation"], "evidence_ids": ["TXT_A"],
            "origin": "direct", "status": "proposed", "reason": "old boilerplate", "uncertainty": []}


def inputs():
    choices = [candidate("X"), candidate("Y", "increase")]
    contract = {
        "schema_version": 1, "case_id": "sensitive-case", "source_kind": "synthetic",
        "fields": {"sensation": {"value": "pressure", "evidence_ids": ["TXT_A"]}},
        "raw_text": "压迫", "boundary": {"start_s": 2, "end_s": 3, "evidence_ids": ["EMG_WINDOW"]},
        "reliability": {"consistency": "undetermined", "risk": True, "reasons": ["No qualified frame"]},
        "context": {"task": "walk", "configuration": "M", "side": "left"},
        "observations": {"TXT_A": {"modality": "text", "field": "sensation", "quote": "压迫",
                                   "start": 0, "end": 2, "source_path": "secret-path"},
                         "EMG_WINDOW": {"modality": "physiology", "start_s": 2, "end_s": 3}},
    }
    match = {"run_id": "internal-record", "participant": {"id": "secret-history"},
             "requirements": [dict(choices[0], reason="secret-old-text"), candidate("Z")],
             "confirmation": {"notes": "secret-notes"}, "score": .9}
    retrieval = {"status": "matched", "best_match": match,
                 "matches": [match, {"raw_text": "secret-other"}],
                 "differences": [{"field": "participant.notes", "historical": "secret-note", "current": ""},
                                 {"field": "side", "historical": "right", "current": "left"}]}
    product = {"configuration": "M", "modules": {c["module"]: {
        "installed": True, "adjustable": True, "parameter": c["parameter"],
        "directions": ["increase", "decrease"]} for c in choices}, "constraints": []}
    run = {"context": {"participant_prior": {"id": "secret-subject", "prior_migration": True},
                       "case_match": retrieval, "product_boundary": product},
           "retrieval": retrieval, "drafts": [], "formulation": {"route": "matched"}}
    return run, contract, choices


def initial_reply():
    return {"skill": "formulation", "decisions": [
        {"candidate_id": "X", "disposition": "select", "evidence_ids": ["TXT_A"],
         "reason": "Pressure at the contact region supports the pressure-relief objective.",
         "uncertainty": ["No qualified frame"]},
        {"candidate_id": "Y", "disposition": "exclude", "evidence_ids": [],
         "reason": "The available evidence supports the first adjustment.", "uncertainty": []}],
        "history": [{"requirement_id": "X", "disposition": "retained", "candidate_id": "X",
                     "reason": "The location changed sides but the proposed action still applies."},
                    {"requirement_id": "Z", "disposition": "excluded", "candidate_id": None,
                     "reason": "The historical action is outside the current choices."}]}


def test_prompt_contains_only_current_analysis_inputs_and_selected_history():
    api = skills()
    run, event, choices = inputs()
    payload = api.prepare_skill("formulation", run, event, choices)
    messages = api.skill_messages("formulation", payload)
    assert [msg["role"] for msg in messages] == ["system", "user"]
    outbound = json.dumps(messages, ensure_ascii=False)
    assert all(value not in outbound for value in ("secret-", "sensitive-case", "internal-record",
                                                   "old boilerplate", "REQ-STRAP", "A24"))
    assert all(value in outbound for value in ("TXT_A", "压迫", "pressure", "prior_migration",
                                               "setting_X", "disposition", "candidate_id"))
    assert "right" in outbound and "case_match" in outbound
    assert payload["candidates"][0]["evidence_ids"] == choices[0]["evidence_ids"]
    assert "source_path" in event["observations"]["TXT_A"]


def test_selection_uses_generated_rationale_uncertainty_and_current_evidence():
    api = skills()
    run, event, choices = inputs()
    payload = api.prepare_skill("formulation", run, event, choices)
    reply = initial_reply()
    draft = api.apply_skill("formulation", payload, reply, choices)
    assert [r["id"] for r in draft] == ["X"]
    assert draft[0]["reason"] == reply["decisions"][0]["reason"]
    assert draft[0]["uncertainty"] == ["No qualified frame"]
    assert draft[0]["design_goal"] == choices[0]["design_goal"] and draft[0]["direction"] == "decrease"
    assert draft[0]["adapted_from"] == {"run_id": "internal-record", "requirement_id": "X", "action": "retained"}
    assert draft[0]["evidence_ids"] == ["TXT_A"]
    assert choices[0]["reason"] == "old boilerplate"
    changes = api.formulation_adaptation(reply)
    assert any(row["id"] == "Z" and "excluded" in row["action"] for row in changes)


@pytest.mark.parametrize("damage", [
    "missing_candidate", "repeated_candidate", "unknown_candidate", "missing_goal_explanation",
    "override_direction", "override_goal", "unobserved_evidence", "unrelated_evidence", "missing_citation",
    "missing_unavailability", "invented_uncertainty", "unknown_history", "unreported_history",
    "duplicate_history", "excluded_candidate_used_in_history", "fake_unchanged_action",
    "fake_adaptation", "excluded_without_reason",
])
def test_invalid_model_output_never_receives_a_completed_draft(damage):
    api = skills()
    run, event, choices = inputs()
    if damage == "fake_unchanged_action":
        run["retrieval"]["best_match"]["requirements"][0]["direction"] = "increase"
    if damage == "fake_adaptation":
        run["retrieval"]["differences"] = []
    payload = api.prepare_skill("formulation", run, event, choices)
    reply = initial_reply()
    first, second = reply["decisions"]
    if damage == "missing_candidate": reply["decisions"].pop()
    if damage == "repeated_candidate": reply["decisions"].append(first)
    if damage == "unknown_candidate": first["candidate_id"] = "other"
    if damage == "missing_goal_explanation": first.pop("reason")
    if damage == "override_direction": first["direction"] = "increase"
    if damage == "override_goal": first["design_goal"] = "invent a goal"
    if damage == "unobserved_evidence": first["evidence_ids"] = ["invented"]
    if damage == "unrelated_evidence": first["evidence_ids"] = ["EMG_WINDOW"]
    if damage == "missing_citation": first["evidence_ids"] = []
    if damage == "missing_unavailability": first["uncertainty"] = []
    if damage == "invented_uncertainty": first["uncertainty"].append("Invented observation")
    if damage == "unknown_history": reply["history"][0]["requirement_id"] = "other"
    if damage == "unreported_history": reply["history"].pop()
    if damage == "duplicate_history": reply["history"].append(reply["history"][0])
    if damage == "excluded_candidate_used_in_history": reply["history"][0]["candidate_id"] = "Y"
    if damage == "fake_adaptation": reply["history"][0]["disposition"] = "adapted"
    if damage == "excluded_without_reason": second["reason"] = "   "
    with pytest.raises(ValueError):
        api.apply_skill("formulation", payload, reply, choices)


def test_unmatched_run_cannot_adopt_history():
    api = skills()
    run, event, choices = inputs()
    run["retrieval"] = run["context"]["case_match"] = {"status": "unmatched", "best_match": None}
    payload = api.prepare_skill("formulation", run, event, choices)
    reply = initial_reply()
    with pytest.raises(ValueError):
        api.apply_skill("formulation", payload, reply, choices)
    reply["history"] = []
    assert "adapted_from" not in api.apply_skill("formulation", payload, reply, choices)[0]


def test_case_match_exposes_recorded_trigger_phase_differences_for_adaptation():
    api = skills()
    run, event, choices = inputs()
    difference = {"field": "event.trigger_phase", "historical": "initial contact", "current": "stance"}
    run["context"]["case_match"]["differences"].append(difference)
    payload = api.prepare_skill("formulation", run, event, choices)
    sent = json.loads(api.skill_messages("formulation", payload)[1]["content"])
    assert difference in sent["case_match"]["differences"]


def test_event_contract_with_absent_facial_observation_retains_explicit_null():
    api = skills()
    run, event, choices = inputs()
    event["observations"]["FACE_PSPI"] = None
    payload = api.prepare_skill("formulation", run, event, choices)
    outbound = json.loads(api.skill_messages("formulation", payload)[1]["content"])
    assert outbound["event"]["observations"]["FACE_PSPI"] is None
    assert api.apply_skill("formulation", payload, initial_reply(), choices)[0]["uncertainty"]


def reconciliation():
    run, event, choices = inputs()
    old = [deepcopy(choices[0]), candidate("Z")]
    run["drafts"] = [{"version": 3, "requirements": old}]
    run["requirements"] = old
    run["reconciliation"] = {"status": "sat", "model": {"setting_X": -1, "setting_Y": 1, "setting_Z": 0},
        "trace": [{"id": "RULE_" + key, "expression": "setting_" + key, "satisfied": True} for key in "XYZ"]}
    decisions = [{"candidate_id": key, "change": change, "constraint_ids": ["RULE_" + key],
                  "evidence_ids": ["TXT_A"], "reason": f"The supplied constraint determines {key}.",
                  "uncertainty": ["No qualified frame"]}
                 for key, change in zip("XYZ", ["preserved", "added", "removed"])]
    return run, event, choices, {"skill": "reconciliation", "source_draft_version": 3, "decisions": decisions}


def test_reconciliation_records_exact_solver_changes_and_source_version():
    api = skills()
    run, event, choices, reply = reconciliation()
    payload = api.prepare_skill("reconciliation", run, event, choices)
    result = api.apply_skill("reconciliation", payload, reply, choices)
    assert [r["id"] for r in result] == ["X", "Y"]
    assert result[1]["reconciliation_basis"] == {
        "source_draft_version": 3, "change": "added", "constraint_ids": ["RULE_Y"]}
    assert result[0]["reason"] == reply["decisions"][0]["reason"]


def test_reconciliation_sees_the_solver_soft_priorities_in_their_original_order():
    api = skills()
    run, event, choices, _ = reconciliation()
    priorities = [{"id": "keep_X", "parameter": "setting_X", "target": -1, "satisfied": True},
                  {"id": "avoid_Y", "parameter": "setting_Y", "target": 0, "satisfied": False}]
    run["reconciliation"]["objective"] = {"ordering": "lexicographic", "priorities": deepcopy(priorities)}
    run["reconciliation"]["objective"]["priorities"][0]["private_note"] = "never send"
    payload = api.prepare_skill("reconciliation", run, event, choices)
    outbound = json.loads(api.skill_messages("reconciliation", payload)[1]["content"])
    assert outbound["solver"]["objective"] == {"ordering": "lexicographic", "priorities": priorities}
    assert "never send" not in json.dumps(outbound)
    assert "objective" not in api.prepare_skill("formulation", run, event, choices)
    del run["reconciliation"]["objective"]
    assert "objective" not in api.prepare_skill("reconciliation", run, event, choices)["solver"]


def test_v2_model_input_preserves_field_context_risk_and_the_scoped_frame_reference():
    api = skills()
    run, event, choices = inputs()
    event["schema_version"] = 2
    event["fields"]["trigger_phase"] = {"value": "stance", "evidence_ids": ["T_PHASE"],
                                        "context_refs": ["context.task", "boundary"]}
    event["fields"]["contributing_factor"] = {"value": None, "evidence_ids": [], "context_refs": []}
    event["reliability"].update(risk=False, paper_risk=False, review_required=True,
                                physiology_confidence_threshold=.65)
    event["observations"]["FACE_PSPI"] = {"modality": "facial", "available": True,
        "representative_frame": {"media_slot": "frame", "kind": "synthetic_schematic",
                                 "time_s": 2.5, "private_path": "secret-path"}}
    def outgoing():
        payload = api.prepare_skill("formulation", run, event, choices)
        return json.loads(api.skill_messages("formulation", payload)[1]["content"])["event"]
    projected = outgoing()
    assert projected["fields"]["trigger_phase"]["context_refs"] == ["context.task", "boundary"]
    assert projected["fields"]["contributing_factor"]["context_refs"] == []
    assert projected["reliability"] == event["reliability"]
    assert projected["observations"]["FACE_PSPI"]["representative_frame"] == {
        "media_slot": "frame", "kind": "synthetic_schematic", "time_s": 2.5}
    event["observations"]["FACE_PSPI"]["representative_frame"] = None
    assert outgoing()["observations"]["FACE_PSPI"]["representative_frame"] is None
    assert "secret-path" not in json.dumps(projected)


@pytest.mark.parametrize("damage", ["stale", "untraced_constraint", "unrelated", "missing_added",
                                    "missing_removed", "preserved_instead_of_added"])
def test_reconciliation_rejects_untraceable_changes(damage):
    api = skills()
    run, event, choices, reply = reconciliation()
    payload = api.prepare_skill("reconciliation", run, event, choices)
    if damage == "stale": reply["source_draft_version"] = 2
    if damage == "untraced_constraint": reply["decisions"][1]["constraint_ids"] = ["OTHER"]
    if damage == "unrelated": reply["decisions"][1]["constraint_ids"] = ["RULE_X"]
    if damage == "missing_added": reply["decisions"].pop(1)
    if damage == "missing_removed": reply["decisions"].pop()
    if damage == "preserved_instead_of_added": reply["decisions"][1]["change"] = "preserved"
    with pytest.raises(ValueError):
        api.apply_skill("reconciliation", payload, reply, choices)


def test_infeasible_solution_never_builds_a_reconciliation_call():
    api = skills()
    run, event, choices, _ = reconciliation()
    run["reconciliation"]["status"] = "unsat"
    with pytest.raises(ValueError):
        api.prepare_skill("reconciliation", run, event, choices)


def test_solver_exposes_action_rules_and_a_domain_bound_alone_cannot_explain_a_change():
    api = skills()
    run, event, choices, reply = reconciliation()
    run["reconciliation"]["trace"].append({
        "id": "H_DOMAIN", "kind": "hard", "expression": "setting_Y <= 1", "satisfied": True})
    payload = api.prepare_skill("reconciliation", run, event, choices)
    assert payload["solver"]["action_constraints"]["Y"] == ["RULE_Y"]
    reply["decisions"][1]["constraint_ids"] = ["H_DOMAIN"]
    with pytest.raises(ValueError):
        api.apply_skill("reconciliation", payload, reply, choices)
