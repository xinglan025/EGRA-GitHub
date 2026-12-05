"""The model-facing event carries verifiable observations from the current case."""
from copy import deepcopy
from importlib import import_module

import pytest

from egra_core.dataset import read_manifest
from egra_core.evidence import build_event_package, grounding_issues, modality_consistency
from egra_core.generate import generate_dataset
from egra_core.sensing import analyze_case


@pytest.fixture(scope="module")
def events(tmp_path_factory):
    root = tmp_path_factory.mktemp("evidence-contract")
    generate_dataset(root)
    result = {}
    for case in read_manifest(root):
        analysis = analyze_case(case, root)
        result[case["case_id"]] = (case, analysis, build_event_package(case, analysis))
    return result


def contract_api():
    try:
        return import_module("egra_core.evidence_contract")
    except ModuleNotFoundError as exc:
        pytest.fail(f"The event contract or its validator is unavailable: {exc}")


def test_contract_grounds_five_fields_and_keeps_the_original_package(events):
    api = contract_api()
    case, analysis, package = events["A24"]
    original = deepcopy(package)
    result = api.build_evidence_contract(case, analysis, package)
    api.validate_evidence_contract(result)
    assert result["schema_version"] == 3
    assert set(result["fields"]) == {"location", "sensation", "severity", "trigger_phase", "contributing_factor"}
    assert result["fields"]["trigger_phase"] == {"value": None, "evidence_ids": [], "context_refs": []}
    assert result["fields"]["contributing_factor"] == {"value": "strap pressure", "evidence_ids": ["TXT_FACTOR"],
                                                     "context_refs": ["context.configuration"]}
    span = result["observations"]["TXT_FACTOR"]
    assert result["raw_text"][span["start"]:span["end"]] == span["quote"] == "绑带勒得太紧"
    assert result["boundary"] == {"start_s": 9.006, "end_s": 16.51, "evidence_ids": ["EMG_WINDOW"]}
    assert result["observations"]["FACE_PSPI"]["time_s"] == 12.0
    assert result["observations"]["FACE_PSPI"]["pspi"] == pytest.approx(6.2)
    assert result["observations"]["FACE_PSPI"]["representative_frame"] == {
        "media_slot": "face", "kind": "synthetic_schematic", "time_s": 12.0}
    assert result["reliability"]["facial_quality"] == result["observations"]["FACE_PSPI"]["quality"]
    severity = result["observations"]["EMG_SEVERITY"]
    assert severity["severity"] == "moderate"
    assert severity["confidence"] == analysis["physiology"]["confidence"]
    assert severity["baseline_rms"] > 0
    assert result["context"]["activity"]["evidence_ids"] == ["TXT_ACTIVITY", "EMG_WINDOW"]
    result["reliability"]["reasons"].append("a caller's note")
    assert package == original


def test_missing_face_keeps_the_observed_absence(events):
    case, analysis, package = events["FACE_MISSING"]
    result = contract_api().build_evidence_contract(case, analysis, package)
    face = result["observations"]["FACE_PSPI"]
    assert face["available"] is False
    assert all(face[key] is None for key in ("pspi", "level", "quality", "time_s"))
    assert result["reliability"]["consistency"] == "undetermined"
    assert result["reliability"]["risk"] is False and result["reliability"]["review_required"] is True
    assert face["representative_frame"] is None
    assert result["reliability"]["facial_quality"] is None


@pytest.mark.parametrize("path,value", [
    (("fields", "sensation", "evidence_ids"), ["ABSENT"]),
    (("fields", "sensation", "evidence_ids"), ["TXT_LOCATION"]),
    (("observations", "TXT_FACTOR", "end"), 21),
    (("observations", "EMG_WINDOW", "end_s"), 2.0),
    (("observations", "FACE_PSPI", "time_s"), 22.0),
    (("observations", "EMG_SEVERITY", "confidence"), float("nan")),
    (("fields", "trigger_phase", "value"), "weight bearing"),
    (("observations", "FACE_PSPI", "unknown_input"), 1),
])
def test_contract_rejects_unresolvable_or_invalid_observations(events, path, value):
    api = contract_api()
    result = api.build_evidence_contract(*events["A24"])
    parent = result
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    with pytest.raises(api.EvidenceContractError):
        api.validate_evidence_contract(result)


def test_builder_rejects_a_package_detached_from_its_inputs(events):
    api = contract_api()
    case, analysis, package = events["A24"]
    stale = deepcopy(package)
    stale["fields"]["severity"]["value"] = "severe"
    with pytest.raises(api.EvidenceContractError):
        api.build_evidence_contract(case, analysis, stale)


def test_required_event_field_cannot_be_removed_from_a_standalone_contract(events):
    api = contract_api()
    result = api.build_evidence_contract(*events["A24"])
    result["fields"].pop("location")
    with pytest.raises(api.EvidenceContractError):
        api.validate_evidence_contract(result)


def test_missing_face_cannot_be_displayed_as_unflagged(events):
    api = contract_api()
    result = api.build_evidence_contract(*events["FACE_MISSING"])
    result["reliability"]["review_required"] = False
    with pytest.raises(api.EvidenceContractError):
        api.validate_evidence_contract(result)


@pytest.mark.parametrize("case_id,confidence,level,expected_risk", [
    ("FACE_MISSING", 0.60, 2, False), ("FACE_MISSING", 0.59, 2, True),
    ("A24", 0.59, 2, True), ("A24", 0.95, 1, True), ("A24", 0.95, 0, True),
])
def test_equation_9_preserves_measured_events_for_review(events, case_id, confidence, level, expected_risk):
    case, run, _ = deepcopy(events[case_id])
    emg = {**run["physiology"], "confidence": confidence, "level": level,
           "severity": ("none", "mild", "moderate", "severe")[level]}
    emg.pop("class_probabilities")
    run["physiology"] = emg
    observed = next(row["value"] for row in run["evidence"] if row["id"] == "EMG_SEVERITY")
    observed.update({key: emg[key] for key in ("confidence", "level", "severity")})
    run["reliability"].update(consistency=modality_consistency(emg, run["facial"]), risk=True, paper_risk=expected_risk)
    package = build_event_package(case, run)
    result = contract_api().build_evidence_contract(case, run, package)
    assert result["reliability"]["risk"] is expected_risk
    assert result["reliability"]["review_required"] is True
    assert result["observations"]["EMG_SEVERITY"]["level"] == level
    if expected_risk:
        assert grounding_issues(case, package)
    result["reliability"]["risk"] = not expected_risk
    with pytest.raises(contract_api().EvidenceContractError):
        contract_api().validate_evidence_contract(result)


def test_unknown_text_keeps_the_measured_event_and_cannot_ground_requirements(events):
    from egra_core.report_semantics import extract_report
    case, analysis, _ = deepcopy(events["A24"])
    case["raw_text"] = "左膝内侧有压迫，具体原因不清楚。"
    analysis["semantics"], spans = extract_report(case["raw_text"], case["side"])
    analysis["evidence"] = [row for row in analysis["evidence"] if row["modality"] != "text"] + spans
    package = build_event_package(case, analysis)
    event = contract_api().build_evidence_contract(case, analysis, package)
    assert event["raw_text"] == case["raw_text"]
    assert event["fields"]["contributing_factor"] == {"value": None, "evidence_ids": [], "context_refs": []}
    assert event["context"]["activity"] == {"value": None, "evidence_ids": []}
    assert event["reliability"]["review_required"] and grounding_issues(case, package)


def test_legacy_event_preserves_its_original_admission_shape_and_missing_face_flag(events):
    event = contract_api().build_evidence_contract(*events["FACE_MISSING"], schema_version=1)
    assert event["schema_version"] == 1 and event["reliability"]["risk"] is True
    assert "review_required" not in event["reliability"]
    assert "context_refs" not in event["fields"]["contributing_factor"]
    assert "representative_frame" not in event["observations"]["FACE_PSPI"]
    contract_api().validate_evidence_contract(event)


@pytest.mark.parametrize("damage", ["pspi_class", "context_binding", "vocabulary", "still_time"])
def test_v2_validates_the_origin_of_each_modality_and_field_binding(events, damage):
    api = contract_api()
    event = api.build_evidence_contract(*events["A24"])
    if damage == "pspi_class":
        event["observations"]["FACE_PSPI"]["level"] = 2
    elif damage == "context_binding":
        event["fields"]["contributing_factor"]["context_refs"] = ["context.task"]
    elif damage == "vocabulary":
        event["fields"]["sensation"]["value"] = event["observations"]["TXT_SENSATION"]["normalized"] = "invented"
    else:
        event["observations"]["FACE_PSPI"]["representative_frame"]["time_s"] += 0.1
    with pytest.raises(api.EvidenceContractError):
        api.validate_evidence_contract(event)


def test_known_phase_has_text_task_and_timing_even_when_no_still_matches(events):
    from egra_core.report_semantics import extract_report
    case, analysis, _ = deepcopy(events["A24"])
    case["raw_text"] += "本次承重时尤其明显。"
    analysis["semantics"], spans = extract_report(case["raw_text"], case["side"])
    analysis["evidence"] = [row for row in analysis["evidence"] if row["modality"] != "text"] + spans
    face = next(row["value"] for row in analysis["evidence"] if row["id"] == "FACE_PSPI")
    face.update(frame_url=None, frame_time_s=None)
    analysis["facial"].update(frame_url=None, frame_time_s=None)
    event = contract_api().build_evidence_contract(case, analysis, build_event_package(case, analysis))
    assert event["fields"]["trigger_phase"] == {
        "value": "weight bearing", "evidence_ids": ["TXT_TRIGGER_PHASE", "EMG_WINDOW"],
        "context_refs": ["context.task", "boundary"]}
    assert event["observations"]["FACE_PSPI"]["time_s"] == 12.0
    assert event["observations"]["FACE_PSPI"]["representative_frame"] is None


def test_another_media_slot_cannot_be_cited_as_the_representative_frame(events):
    case, analysis, _ = deepcopy(events["A24"])
    for face in (analysis["facial"], next(row["value"] for row in analysis["evidence"] if row["id"] == "FACE_PSPI")):
        face["frame_url"] = "/datasets/other/frame.png"
    event = contract_api().build_evidence_contract(case, analysis, build_event_package(case, analysis))
    assert event["observations"]["FACE_PSPI"]["representative_frame"] is None


def test_archived_v2_keeps_original_frame_and_reliability_shape(events):
    event = contract_api().build_evidence_contract(*events["A24"], schema_version=2)
    assert event["observations"]["FACE_PSPI"]["representative_frame"]["media_slot"] == "frame"
    assert "facial_quality" not in event["reliability"]


def test_v3_checks_reliability_quality_against_measured_frame(events):
    event = contract_api().build_evidence_contract(*events["A24"])
    event["reliability"]["facial_quality"] = None
    with pytest.raises(contract_api().EvidenceContractError, match="facial_quality"):
        contract_api().validate_evidence_contract(event)


def test_unmapped_span_survives_without_a_normalized_value(events):
    case, analysis, _ = deepcopy(events["A24"])
    analysis["semantics"]["factor"] = None
    row = next(item for item in analysis["evidence"] if item["id"] == "TXT_FACTOR")
    row["value"].pop("normalized")
    event = contract_api().build_evidence_contract(case, analysis, build_event_package(case, analysis))
    assert event["fields"]["contributing_factor"] == {"value": None, "evidence_ids": [], "context_refs": []}
    observed = event["observations"]["TXT_FACTOR"]
    assert observed["quote"] == event["raw_text"][observed["start"]:observed["end"]] == row["value"]["span"]["text"]
    assert "normalized" not in observed and event["reliability"]["review_required"]


def test_two_reported_sides_preserve_their_separate_observations(events):
    from egra_core.report_semantics import extract_report
    case, analysis, _ = deepcopy(events["A24"])
    case["raw_text"] = "下楼时左膝内侧压迫，绑带过紧。右膝也有压迫。"
    analysis["semantics"], rows = extract_report(case["raw_text"], case["side"])
    analysis["evidence"] = [item for item in analysis["evidence"] if item["modality"] != "text"] + rows
    package = build_event_package(case, analysis)
    event = contract_api().build_evidence_contract(case, analysis, package)
    side = event["context"]["reported_side"]
    assert side["value"] == "ambiguous"
    assert {event["observations"][ref]["normalized"] for ref in side["evidence_ids"]} == {"left", "right"}
    assert event["reliability"]["review_required"] and grounding_issues(case, package)
    side["evidence_ids"] = side["evidence_ids"][:1]
    with pytest.raises(contract_api().EvidenceContractError, match="reported_side"):
        contract_api().validate_evidence_contract(event)


@pytest.mark.parametrize("confidence,threshold,admit", [(0.65, 0.70, False), (0.55, 0.50, True), (0.65, 0.65, True)])
def test_admission_honors_the_recorded_confidence_threshold(events, confidence, threshold, admit):
    case, analysis, _ = deepcopy(events["A24"])
    analysis["reliability"].pop("paper_risk")
    analysis["reliability"]["physiology_confidence_threshold"] = threshold
    analysis["physiology"]["confidence"] = confidence
    analysis["physiology"].pop("class_probabilities")
    next(item["value"] for item in analysis["evidence"] if item["id"] == "EMG_SEVERITY")["confidence"] = confidence
    package = build_event_package(case, analysis)
    event = contract_api().build_evidence_contract(case, analysis, package)
    assert event["reliability"]["risk"] is not admit
    assert (not grounding_issues(case, package)) is admit
