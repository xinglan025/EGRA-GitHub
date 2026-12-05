"""Domain tests use a complete controlled sensing contract; the solver/storage are real."""
from copy import deepcopy
import importlib

import pytest


def components():
    try:
        workflow = importlib.import_module("egra_core.workflow")
        storage = importlib.import_module("egra_core.storage")
    except ModuleNotFoundError as exc:
        pytest.fail(f"Required workflow implementation is absent: {exc}")
    return workflow.Workflow, storage.Storage


RAW_TEXT = "下楼时左膝内侧压迫，绑带太紧"


def case(case_id="A24", adjustable=True, migration=True):
    return {
        "case_id": case_id, "title": "SYNTHETIC contact case", "scenario": "contact discomfort",
        "source_kind": "synthetic", "seed": 24, "sampling_rate_hz": 1000, "duration_s": 24,
        "signal_path": f"{case_id}/signal.csv", "face_au_path": f"{case_id}/face_au.csv",
        "video_path": f"{case_id}/video.mp4", "frame_path": f"{case_id}/frame.png",
        "raw_text": RAW_TEXT, "anchor": {"start": 8, "end": 18},
        "participant": {"id": "DEMO", "prior_migration": migration}, "task": "stair descent",
        "configuration": "C2", "side": "left", "product": {"liner_adjustable": adjustable},
    }


def observation(face=True):
    spans = []
    for field, literal in (("location", "膝内侧"), ("sensation", "压迫"),
                           ("activity", "下楼"), ("factor", "绑带太紧")):
        start = RAW_TEXT.index(literal)
        spans.append({"field": field, "text": literal, "start": start,
                      "end": start + len(literal), "evidence_id": f"TXT_{field.upper()}"})
    analysis = {
        "boundary": {"start": 9.0, "end": 17.0, "method": "RMS contrast"},
        "physiology": {"severity": "moderate", "level": 2, "confidence": .8,
                       "method": "synthetic demo classifier", "class_probabilities": {"moderate": .8}},
        "facial": {"available": face, "frame_url": "/datasets/A24/frame.png" if face else None,
                   "video_url": "/datasets/A24/video.mp4", "pspi": 5.0 if face else None,
                   "quality": .95 if face else None, "time": 12.0 if face else None,
                   "level": 2 if face else None, "method": "PSPI"},
        "semantics": {"location": "medial knee contact", "sensation": "pressure",
                      "activity": "stair descent", "factor": "strap pressure", "spans": spans},
        "reliability": {"consistency": "supported" if face else "undetermined", "risk": not face,
                        "reasons": [] if face else ["Facial evidence absent"]},
        "chart": {"times": [0, 1], "raw": [.1, .2], "rms": [.1, .2], "channel": "emg_medial", "sampling_rate_hz": 1000},
        "evidence": [
            {"id": span["evidence_id"], "modality": "text", "description": span["field"],
             "value": {"span": span}} for span in spans
        ] + [
        ],
    }
    analysis["evidence"].extend([
        {"id": "EMG_WINDOW", "modality": "physiology", "value": deepcopy(analysis["boundary"])},
        {"id": "EMG_SEVERITY", "modality": "physiology", "value": {
            key: analysis["physiology"][key] for key in ("severity", "confidence", "level")}},
        {"id": "FACE_PSPI", "modality": "facial", "value": deepcopy(analysis["facial"])},
    ])
    return analysis


def engine(tmp_path, data=None):
    Workflow, Storage = components()
    store = Storage(tmp_path / "history.sqlite3")
    return Workflow(tmp_path, store, sensing_fn=lambda c, root: deepcopy(data or observation())), store


def test_adjustable_liner_reconciles_actual_z3_constraints(tmp_path):
    flow, store = engine(tmp_path)
    run = flow.run(case())
    assert run["status"] == "VALID"
    assert run["solver"]["status"] == "sat"
    assert run["solver"]["model"] == {"strap_preload": -1, "cushion_contact_area": 1, "liner_retention": 1}
    assert any(r["parameter"] == "liner_retention" and r["origin"] == "reconciled" for r in run["requirements"])
    assert [step["status"] for step in run["validation_steps"]] == ["RECONCILE", "VALID"]
    assert [draft["kind"] for draft in run["drafts"]] == ["initial", "reconciled"]
    assert [r["id"] for r in run["drafts"][0]["requirements"]] == ["REQ-STRAP", "REQ-CUSHION"]
    assert [s["name"] for s in run["stages"]] == [
        "ingest", "localize", "ground", "retrieve", "formulate", "validate", "reconcile", "validate", "persist"
    ]
    first_pass = run["validation_steps"][0]
    assert set(first_pass["conflicts"]) <= {constraint["id"] for constraint in first_pass["constraints"]}
    assert first_pass["solver_status"] == "unsat"
    assert run["reconciliation"]["objective"]["priorities"][0]["id"] == "preserve_initial_strap_preload"
    optimum = {row["id"]: row for row in run["reconciliation"]["trace"]}
    assert optimum["H_FIXED_LINER"]["active"] is False
    assert optimum["D5_NO_UNNEEDED_CHANGE"]["active"] is False
    assert optimum["D4_RETENTION_COMPENSATION"]["active"] is True
    assert optimum["D4_RETENTION_COMPENSATION"]["constrained_parameters"] == ["liner_retention"]
    assert run["event_package"]["fields"]["trigger_phase"]["context"] == ["task", "boundary"]
    assert run["event_package"]["fields"]["severity"]["evidence_ids"] == ["EMG_SEVERITY"]
    assert all(s["elapsed_ms"] >= 0 for s in run["stages"])
    assert store.get_run(run["run_id"])["solver"] == run["solver"]
    assert all(c["satisfied"] for c in run["constraints"])


def test_fixed_liner_is_unsatisfiable_and_not_confirmable(tmp_path):
    flow, store = engine(tmp_path)
    run = flow.run(case("LOCKED_LINER", adjustable=False))
    assert run["status"] == "UNRESOLVED"
    assert run["solver"]["status"] == "unsat"
    assert run["solver"]["model"] is None
    assert "H_FIXED_LINER" in run["handoff"]["conflicts"]
    sources = {row["id"]: row for row in run["handoff"]["conflict_sources"]}
    assert set(sources) == set(run["handoff"]["conflicts"])
    assert sources["H_FIXED_LINER"]["context_refs"] == ["/context/product_boundary/modules/liner/adjustable"]
    assert run["context"]["product_boundary"]["modules"]["liner"]["adjustable"] is False
    assert [r["id"] for r in run["handoff"]["requirements"]] == ["REQ-STRAP", "REQ-CUSHION"]
    assert len(run["solver"]["unsat_core"]) >= 3
    assert any(c["satisfied"] is False for c in run["constraints"])
    with pytest.raises(ValueError, match="VALID"):
        store.confirm(run["run_id"], "confirm", "do not allow")
    assert store.confirmed_memory() == []


def test_missing_face_keeps_uncertainty_visible(tmp_path):
    from egra_core.requirements import is_confirmable_snapshot

    flow, _ = engine(tmp_path, observation(face=False))
    run = flow.run(case("FACE_MISSING"))
    assert run["status"] == "VALID"
    assert run["analysis"]["reliability"]["consistency"] == "undetermined"
    assert run["review_required"] is True
    assert run["analysis"]["facial"]["pspi"] is None
    assert run["evidence_contract"]["reliability"]["risk"] is False
    assert is_confirmable_snapshot(run)
    run["review_required"] = False
    assert not is_confirmable_snapshot(run)


@pytest.mark.parametrize("field", ["location", "sensation", "activity", "factor"])
def test_missing_required_semantics_recovers_without_invented_requirements(tmp_path, field):
    analysis = observation()
    analysis["semantics"][field] = None
    flow, store = engine(tmp_path, analysis)
    run = flow.run(case())
    assert run["status"] == "RECOVER"
    assert run["requirements"] == []
    assert run["solver"]["status"] == "not_run"
    with pytest.raises(ValueError, match="VALID"):
        store.confirm(run["run_id"], "confirm")


def test_only_confirmed_memory_survives_restart_and_reject_removes_it(tmp_path):
    flow, store = engine(tmp_path)
    first = flow.run(case())
    assert store.confirmed_memory() == []
    store.confirm(first["run_id"], "confirm", "reviewed synthetic demo")
    Workflow, Storage = components()
    restarted = Storage(tmp_path / "history.sqlite3")
    next_run = Workflow(tmp_path, restarted, sensing_fn=lambda c, root: observation()).run(case("FACE_MISSING"))
    assert any(m["run_id"] == first["run_id"] for m in next_run["retrieval"]["matches"] if m["origin"] == "confirmed_memory")
    assert next_run["formulation"]["route"] == "matched"
    assert next_run["formulation"]["source_run_id"] == first["run_id"]
    assert all(r["adapted_from"]["run_id"] == first["run_id"] for r in next_run["drafts"][0]["requirements"])
    rejected = restarted.confirm(first["run_id"], "reject", "withdraw confirmation")
    assert rejected["confirmation"]["decision"] == "reject"
    assert restarted.confirmed_memory() == []
    restarted.confirm(first["run_id"], "reject")
    later = flow.run(case())
    assert not any(m["origin"] == "confirmed_memory" for m in later["retrieval"]["matches"])
    assert len(restarted.list_runs()) == 3


def test_invalid_confirmation_decision_cannot_mutate_memory(tmp_path):
    flow, store = engine(tmp_path)
    run = flow.run(case())
    with pytest.raises(ValueError):
        store.confirm(run["run_id"], "maybe")
    assert store.get_run(run["run_id"])["confirmation"] is None


def test_sensing_error_is_persisted_as_recover(tmp_path):
    Workflow, Storage = components()
    store = Storage(tmp_path / "history.sqlite3")
    def broken_sensing(c, root):
        raise FileNotFoundError("signal.csv is absent")
    run = Workflow(tmp_path, store, sensing_fn=broken_sensing).run(case())
    assert run["status"] == "RECOVER"
    assert run["requirements"] == []
    assert any(s["status"] == "error" for s in run["stages"])
    assert store.get_run(run["run_id"])["status"] == "RECOVER"


def test_storage_releases_database_file_after_operations_on_windows(tmp_path):
    flow, store = engine(tmp_path)
    run = flow.run(case())
    store.confirm(run["run_id"], "confirm")
    assert store.get_run(run["run_id"])["status"] == "VALID"
    assert len(store.list_runs()) == 1
    assert len(store.confirmed_memory()) == 1
    # A still-open SQLite handle blocks a move on Windows even after transaction exit.
    moved = tmp_path / "closed.sqlite3"
    store.db_path.rename(moved)
    assert moved.exists()


def test_validator_rejects_assertion_without_bound_sensation_span(tmp_path):
    analysis = observation()
    analysis["semantics"]["spans"][1]["start"] = 0
    flow, _ = engine(tmp_path, analysis)
    run = flow.run(case())
    assert run["status"] == "RECOVER"
    assert run["handoff"]["reasons"]
    assert not run["drafts"]


@pytest.mark.parametrize("damage", ["missing_window", "detached_window", "wrong_severity", "low_confidence",
                                    "detached_face", "unaligned_face"])
def test_validator_rejects_observations_unbound_to_the_measured_event(tmp_path, damage):
    analysis = observation()
    evidence = {item["id"]: item for item in analysis["evidence"]}
    if damage == "missing_window":
        analysis["evidence"].remove(evidence["EMG_WINDOW"])
    elif damage == "detached_window":
        evidence["EMG_WINDOW"]["value"] = {"start": 2.0, "end": 3.0}
    elif damage == "wrong_severity":
        evidence["EMG_SEVERITY"]["value"] = {"severity": "none", "level": 0, "confidence": 0.8}
    elif damage == "low_confidence":
        analysis["physiology"]["confidence"] = 0.4
        evidence["EMG_SEVERITY"]["value"] = {"severity": "moderate", "level": 2, "confidence": 0.4}
    elif damage == "detached_face":
        analysis["facial"]["time"] = 12.5
    else:
        analysis["facial"]["time"] = 3.0
        if "FACE_PSPI" in evidence:
            evidence["FACE_PSPI"]["value"] = deepcopy(analysis["facial"])
    flow, _ = engine(tmp_path, analysis)
    run = flow.run(case())
    assert run["status"] == "RECOVER"
    assert run["solver"]["status"] == "not_run"
    assert not run["requirements"]
    if damage == "low_confidence":
        assert run["evidence_contract"]["fields"]["severity"]["value"] == "moderate"
        assert run["evidence_contract"]["reliability"]["risk"] is True
        assert run["handoff"]["evidence_contract"] == run["evidence_contract"]


@pytest.mark.parametrize("installed, initial", [
    (["strap", "liner"], ["REQ-STRAP"]),
    (["hinge", "liner"], []),
])
def test_formulation_offers_only_actions_within_the_current_product_boundary(tmp_path, installed, initial):
    entry = case()
    entry["product"]["installed_modules"] = installed
    flow, store = engine(tmp_path)
    run = flow.run(entry)
    assert [r["id"] for r in (run["drafts"][0]["requirements"] if run["drafts"] else [])] == initial
    assert set(run["formulation"]["boundary_exclusions"]) == {"REQ-STRAP", "REQ-CUSHION"} - set(initial)
    if initial:
        assert run["status"] == "VALID"
        assert [item["id"] for item in run["requirements"]] == ["REQ-STRAP", "REQ-LINER"]
        store.confirm(run["run_id"], "confirm")
        assert len(store.confirmed_memory()) == 1
    else:
        assert run["status"] == "UNRESOLVED" and store.confirmed_memory() == []
        assert run["handoff"]["reason_code"] == "no_feasible_candidate"
        assert run["execution"]["llm_calls"] == 0


def test_failed_reconciliation_finalizes_current_candidate_for_handoff(tmp_path, monkeypatch):
    from egra_core.constraints import BraceConstraints
    def unknown(self):
        return {"status": "unknown", "model": None, "trace": [], "message": "No optimum established"}
    monkeypatch.setattr(BraceConstraints, "reconcile", unknown)
    flow, _ = engine(tmp_path)
    run = flow.run(case())
    assert run["status"] == "UNRESOLVED"
    assert run["candidates"][-1]["outcome"] == "unresolved"
    assert run["drafts"][0]["requirements"][0]["status"] == "proposed"


def test_individual_limit_on_compensating_liner_is_a_traced_hard_conflict(tmp_path):
    entry = case()
    entry["participant"]["allowed_directions"] = {"liner_retention": []}
    flow, store = engine(tmp_path)
    run = flow.run(entry)
    assert run["status"] == "UNRESOLVED" and not store.confirmed_memory()
    restricted = next(row for row in run["handoff"]["conflict_sources"] if row["id"] == "H_INDIVIDUAL_LINER")
    assert restricted["context_refs"] == ["/context/participant_prior/allowed_directions/liner_retention"]


def test_solver_orders_preferences_after_selected_goals_and_keeps_unselected_actions_neutral():
    from egra_core.constraints import BraceConstraints
    from egra_core.context import product_boundary
    from egra_core.requirements import CUSHION

    entry = case()
    entry["participant"]["preferred_directions"] = {"strap_preload": "decrease", "liner_retention": "increase"}
    boundary = product_boundary(entry, observation()["semantics"])
    selected = [{"parameter": CUSHION.parameter, "direction": "increase", "evidence_ids": ["TXT_LOCATION"]}]
    optimum = BraceConstraints(entry, boundary, selected).reconcile()
    assert optimum["model"] == {"strap_preload": 0, "cushion_contact_area": 1, "liner_retention": 0}
    assert [(p["id"], p["satisfied"]) for p in optimum["objective"]["priorities"]] == [
        ("preserve_initial_cushion_contact_area", True),
        ("prefer_individual_strap_preload", False), ("prefer_individual_liner_retention", False),
        ("avoid_unneeded_strap_preload_change", True), ("avoid_unneeded_liner_retention_change", True),
    ]


def test_exhausted_budget_reports_the_actual_handoff_not_another_solver_attempt(tmp_path, monkeypatch):
    from egra_core import workflow
    monkeypatch.setattr(workflow, "MAX_RECONCILIATIONS", 0)
    flow, _ = engine(tmp_path)
    run = flow.run(case())
    assert run["status"] == "UNRESOLVED"
    assert run["candidates"][-1]["outcome"] == "unresolved"
    assert run["validation_steps"][-1]["status"] == "RECONCILE"
    assert run["validation_steps"][-1]["next_action"] == "expert_handoff"
    assert run["handoff"]["reason_code"] == "reconciliation_budget_exhausted"


def test_permanent_missing_evidence_reports_no_automatic_resolution_even_at_budget(tmp_path, monkeypatch):
    from egra_core import workflow
    monkeypatch.setattr(workflow, "MAX_TRANSITIONS", 2)
    data = observation()
    data["semantics"]["activity"] = None
    flow, _ = engine(tmp_path, data)
    run = flow.run(case())
    assert run["status"] == "RECOVER"
    assert run["handoff"]["reason_code"] == "automatic_resolution_unavailable"


def test_successful_retry_is_bounded_traced_and_learned(tmp_path):
    Workflow, Storage = components()
    store = Storage(tmp_path / "history.sqlite3")
    calls = 0

    def interrupted_once(case_entry, root):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise InterruptedError("synthetic transient read interruption")
        return observation()

    run = Workflow(tmp_path, store, sensing_fn=interrupted_once).run(case())
    assert run["status"] == "VALID"
    assert calls == 2
    assert [step["status"] for step in run["validation_steps"]] == ["RECOVER", "RECONCILE", "VALID"]
    plan = {"action": "retry_sensing", "source": "built_in", "category": "transient_io", "checkpoint": "localize"}
    assert run["validation_steps"][0]["recovery_plan"] == plan
    assert run["recovery_attempts"] == [plan]
    assert Storage(store.db_path).recovery_strategies() == ["retry_sensing"]
    assert store.get_run(run["run_id"]) == run
    calls = 0
    restarted = Workflow(tmp_path, Storage(store.db_path), sensing_fn=interrupted_once)
    repeat = restarted.run(case())
    assert repeat["validation_steps"][0]["recovery_plan"] == {**plan, "source": "workflow_memory"}
    assert repeat["recovery_attempts"] == [{**plan, "source": "workflow_memory"}]
    assert repeat["execution"]["agent_steps"] == 6
    from egra_core.requirements import is_confirmable_snapshot
    assert is_confirmable_snapshot(repeat)
    repeat["recovery_attempts"][0]["source"] = "built_in"
    assert not is_confirmable_snapshot(repeat)


def test_repeated_interruption_hands_off_without_learning(tmp_path):
    Workflow, Storage = components()
    store = Storage(tmp_path / "history.sqlite3")
    calls = 0

    def always_interrupted(case_entry, root):
        nonlocal calls
        calls += 1
        raise InterruptedError("synthetic repeated read interruption")

    run = Workflow(tmp_path, store, sensing_fn=always_interrupted).run(case())
    assert calls == 3
    assert run["status"] == "RECOVER"
    assert run["handoff"]["reason_code"] == "recovery_budget_exhausted"
    assert store.recovery_strategies() == []


def test_valid_two_requirement_draft_does_not_mislabel_reconciliation(tmp_path):
    flow, _ = engine(tmp_path)
    run = flow.run(case(adjustable=False, migration=False))
    assert run["status"] == "VALID"
    assert run["solver"]["model"]["liner_retention"] == 0
    assert [r["id"] for r in run["requirements"]] == ["REQ-STRAP", "REQ-CUSHION"]
    assert [step["status"] for step in run["validation_steps"]] == ["VALID"]
    assert run["formulation"]["route"] == "unmatched"


@pytest.mark.parametrize("change", [
    {"configuration": "C99"},
    {"product_model": "unmapped product"},
    {"side": []},
    {"participant": ["not a record"]},
    {"product": {"liner_adjustable": True, "installed_modules": 12}},
    {"product": {"liner_adjustable": True, "installed_modules": ["unmapped module"]}},
])
def test_unsupported_or_malformed_context_recovers(tmp_path, change):
    flow, storage = engine(tmp_path)
    run = flow.run({**case(), **change})
    assert run["status"] == "RECOVER"
    assert run["handoff"]["reasons"]
    assert run["requirements"] == []
    assert storage.get_run(run["run_id"]) == run


def test_contradictory_modalities_cannot_validate(tmp_path):
    analysis = observation()
    analysis["reliability"].update(consistency="conflict", risk=True, paper_risk=True)
    flow, storage = engine(tmp_path, analysis)
    run = flow.run(case())
    assert run["status"] == "RECOVER"
    assert run["review_required"] is True
    assert "conflict" in " ".join(run["handoff"]["reasons"]).lower()
    with pytest.raises(ValueError, match="VALID"):
        storage.confirm(run["run_id"], "confirm")
