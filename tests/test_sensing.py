"""Behavior checks: reproducibility, measured event, AU scoring, no truth leakage."""
import copy
import hashlib
import importlib
import importlib.util
import json
import shutil
import subprocess
import warnings

import numpy as np
import pytest


def implementations():
    # Missing implementation is an explicit red assertion, not a collection error.
    for name in ("egra_core.generate", "egra_core.sensing"):
        assert importlib.util.find_spec(name) is not None, f"Required implementation missing: {name}"
    return importlib.import_module("egra_core.generate"), importlib.import_module("egra_core.sensing")


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    generator, _ = implementations()
    root = tmp_path_factory.mktemp("sensing")
    return root, generator.generate_dataset(root)


def test_generator_and_sensing_public_contract_exist():
    generator, sensing = implementations()
    assert callable(generator.generate_dataset)
    assert callable(sensing.analyze_case)


def test_generated_cases_reproduce_all_bytes(dataset, tmp_path):
    generator, _ = implementations()
    root, cases = dataset
    assert {case["case_id"] for case in cases} == {"A24", "FACE_MISSING", "LOCKED_LINER"}
    assert generator.generate_dataset(tmp_path) == cases
    for case in cases:
        folder = root / case["case_id"]
        provenance = json.loads((folder / "provenance.json").read_text(encoding="utf-8"))
        for filename, checksum in provenance["sha256"].items():
            contents = (folder / filename).read_bytes()
            assert hashlib.sha256(contents).hexdigest() == checksum
            assert contents == (tmp_path / case["case_id"] / filename).read_bytes()
        assert (folder / "calibration.json").read_bytes() != (folder / "ground_truth.json").read_bytes()


def test_movement_frames_align_portrait_media_with_case_time_and_provenance(dataset):
    from PIL import Image
    root, cases = dataset
    for case in cases:
        expected = [
            {"time_s": 6.0, "path": f"{case['case_id']}/movement-01.png"},
            {"time_s": 9.0, "path": f"{case['case_id']}/movement-02.png"},
            {"time_s": 12.0, "path": f"{case['case_id']}/movement-03.png"},
            {"time_s": 16.0, "path": f"{case['case_id']}/movement-04.png"},
        ]
        assert case.get("movement_frames") == expected
        assert case["movement_frame_path"] == expected[2]["path"]
        folder = root / case["case_id"]
        provenance = json.loads((folder / "provenance.json").read_text(encoding="utf-8"))
        assert provenance["movement_frames"] == [
            {**frame, "width": 360, "height": 640} for frame in expected
        ]
        for frame in expected:
            path = (root / frame["path"]).resolve()
            assert path.is_relative_to(folder.resolve())
            with Image.open(path) as image:
                assert image.format == "PNG"
                assert image.size == (360, 640)
            assert provenance["sha256"][path.name] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_localizer_finds_measured_event_and_bounded_chart(dataset):
    import numpy as np
    _, sensing = implementations()
    root, cases = dataset
    case = cases[0]
    signal = np.genfromtxt(root / case["signal_path"], delimiter=",", names=True)
    assert len(signal) == 24000
    assert signal.dtype.names == ("time_s", "emg_medial", "emg_lateral")
    output = sensing.analyze_case(case, root)
    # Truth generation event is [9, 16.5]; no event metadata is supplied to sensing.
    boundary = output["boundary"]
    assert 8.7 <= boundary["start"] <= 9.4
    assert 16.1 <= boundary["end"] <= 16.9
    chart = output["chart"]
    assert 1 < len(chart["times"]) <= 1200
    assert len(chart["times"]) == len(chart["raw"]) == len(chart["rms"])
    probabilities = output["physiology"]["class_probabilities"]
    assert set(probabilities) == {"none", "mild", "moderate", "severe"}
    assert sum(probabilities.values()) == pytest.approx(1, abs=1e-6)
    assert output["physiology"]["confidence"] == pytest.approx(max(probabilities.values()))
    assert output["physiology"]["level"] == 2
    assert "synthetic" in output["physiology"]["method"].lower()


def test_pspi_uses_max_and_binary_au43_and_ignores_low_confidence(dataset):
    _, sensing = implementations()
    root, cases = dataset
    case = cases[0]
    face_file = root / case["face_au_path"]
    original = face_file.read_bytes()
    try:
        # Hand-derived qualified score = 1 + max(2,3) + max(4,1) + 1 = 9.
        face_file.write_text(
            "time_s,confidence,AU4,AU6,AU7,AU9,AU10,AU43\n"
            "10,0.9,1,2,3,4,1,1\n"
            "11,0.79,5,5,5,5,5,1\n", encoding="utf-8"
        )
        output = sensing.analyze_case(case, root)
        assert output["facial"]["pspi"] == 9
        assert output["facial"]["time"] == 10
        assert output["facial"]["quality"] == 0.9
        assert output["facial"]["level"] == 3
    finally:
        face_file.write_bytes(original)


def test_missing_face_stays_undetermined(dataset):
    _, sensing = implementations()
    root, cases = dataset
    case = next(c for c in cases if c["case_id"] == "FACE_MISSING")
    output = sensing.analyze_case(case, root)
    assert case["face_au_path"] is None
    assert output["facial"]["available"] is False
    assert output["facial"]["pspi"] is None
    assert output["facial"]["frame_url"] is None
    assert output["reliability"]["consistency"] == "undetermined"
    assert output["reliability"]["risk"] is True


def test_truth_deletion_does_not_change_analysis(dataset):
    _, sensing = implementations()
    root, cases = dataset
    case = cases[0]
    before = sensing.analyze_case(case, root)
    truth_file = root / case["case_id"] / "ground_truth.json"
    truth = truth_file.read_bytes()
    try:
        truth_file.unlink()
        assert sensing.analyze_case(case, root) == before
    finally:
        truth_file.write_bytes(truth)


def test_semantic_spans_are_actual_text_and_unknowns_are_null(dataset):
    _, sensing = implementations()
    root, cases = dataset
    case = cases[0]
    output = sensing.analyze_case(case, root)
    assert output["semantics"]["location"] == "medial knee contact"
    for span in output["semantics"]["spans"]:
        assert case["raw_text"][span["start"]:span["end"]] == span["text"]
        assert span["evidence_id"] in {e["id"] for e in output["evidence"]}
    unknown = copy.deepcopy(case)
    unknown["raw_text"] = "设备挺好。"
    semantics = sensing.analyze_case(unknown, root)["semantics"]
    assert all(semantics[field] is None for field in ("location", "sensation", "activity", "factor"))
    assert semantics["spans"] == []


def test_video_decodes_and_matches_full_signal_duration(dataset):
    import imageio_ffmpeg
    root, cases = dataset
    for case in cases:
        assert (root / case["frame_path"]).read_bytes().startswith(b"\x89PNG")
        process = subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "info", "-i", str(root / case["video_path"]),
             "-f", "null", "-"], capture_output=True, text=True, check=True,
        )
        assert "Duration: 00:00:24.00" in process.stderr


def test_low_quality_face_never_supplies_an_available_score(dataset):
    _, sensing = implementations()
    root, cases = dataset
    case = cases[0]
    face_file = root / case["face_au_path"]
    original = face_file.read_bytes()
    try:
        face_file.write_text(
            "time_s,confidence,AU4,AU6,AU7,AU9,AU10,AU43\n10,0.79,5,5,5,5,5,1\n",
            encoding="utf-8",
        )
        output = sensing.analyze_case(case, root)
        assert output["facial"]["available"] is False
        assert output["facial"]["pspi"] is None
        assert output["reliability"]["consistency"] == "undetermined"
    finally:
        face_file.write_bytes(original)


@pytest.mark.parametrize("text", [
    "下楼梯时，左膝内侧接触处没有压迫，绑带并没有勒紧。",
    "下楼梯时，左膝内侧接触处无压痛，绑带并非过紧。",
    "下楼梯时，左膝内侧接触处可能有压迫，绑带似乎过紧。",
    "下楼梯时，左膝内侧接触处是否压迫不确定，绑带是否过紧不清楚。",
])
def test_denied_or_uncertain_pressure_never_supplies_affirmative_evidence(dataset, text):
    _, sensing = implementations()
    root, cases = dataset
    case = {**cases[0], "raw_text": text}
    output = sensing.analyze_case(case, root)
    assert output["semantics"]["sensation"] is None
    assert output["semantics"]["factor"] is None
    assert not {"TXT_SENSATION", "TXT_FACTOR"} & {e["id"] for e in output["evidence"]}
    assert output["reliability"]["risk"] is True


def test_plain_strap_mention_does_not_imply_pressure(dataset):
    _, sensing = implementations()
    root, cases = dataset
    output = sensing.analyze_case({**cases[0], "raw_text": "下楼梯时，左膝内侧接触处有压迫，佩戴绑带。"}, root)
    assert output["semantics"]["sensation"] == "pressure"
    assert output["semantics"]["factor"] is None


def test_default_semantics_preserve_literal_spans_and_pspi_agreement(dataset):
    _, sensing = implementations()
    root, cases = dataset
    output = sensing.analyze_case(cases[0], root)
    assert [(s["field"], s["text"]) for s in output["semantics"]["spans"]] == [
        ("location", "内侧接触处"), ("sensation", "压迫"),
        ("activity", "下楼梯"), ("factor", "绑带勒得太紧"),
        ("reported_side", "左膝"),
    ]
    assert output["facial"]["pspi"] == pytest.approx(6.2)
    assert output["facial"]["frame_url"] == "/datasets/A24/frame.png"
    assert output["facial"]["frame_time_s"] == output["facial"]["time"] == 12
    assert output["facial"]["level"] == 3
    assert output["physiology"]["level"] == 2
    assert output["reliability"]["consistency"] == "supported"


@pytest.mark.parametrize("field,text", [
    ("location", "下楼时感觉膝外侧有压迫，不是膝内侧。绑带过紧。"),
    ("location", "下楼时有压迫，可能是膝内侧。绑带过紧。"),
    ("activity", "不是下楼。膝内侧受到压迫。绑带过紧。"),
    ("activity", "膝内侧受到压迫，可能在下楼时出现。绑带过紧。"),
])
def test_denied_or_uncertain_location_and_activity_remain_unknown(dataset, field, text):
    _, sensing = implementations()
    root, cases = dataset
    output = sensing.analyze_case({**cases[0], "raw_text": text}, root)
    assert output["semantics"][field] is None
    assert output["semantics"]["sensation"] == "pressure"
    assert output["semantics"]["factor"] == "strap pressure"
    assert f"TXT_{field.upper()}" not in {e["id"] for e in output["evidence"]}


def test_trigger_phase_has_its_own_affirmed_span_and_keeps_discomfort_text(dataset):
    _, sensing = implementations()
    root, cases = dataset
    text = "下楼梯承重时，左膝内侧接触处感到不适和压迫，绑带过紧。"
    output = sensing.analyze_case({**cases[0], "raw_text": text}, root)
    semantics = output["semantics"]
    assert {key: semantics[key] for key in ("activity", "location", "sensation", "trigger_phase")} == {
        "activity": "stair descent", "location": "medial knee contact", "sensation": "pressure",
        "trigger_phase": "weight bearing",
    }
    span = next(span for span in semantics["spans"] if span["field"] == "trigger_phase")
    assert text[span["start"]:span["end"]] == "承重"
    assert span["evidence_id"] == "TXT_TRIGGER_PHASE"


@pytest.mark.parametrize("phrase", ["不是承重阶段", "可能是负重阶段", "非承重阶段"])
def test_denied_or_uncertain_trigger_phase_does_not_replace_affirmed_activity(dataset, phrase):
    _, sensing = implementations()
    root, cases = dataset
    text = f"下楼梯时，{phrase}。左膝内侧受到压迫。绑带过紧。"
    output = sensing.analyze_case({**cases[0], "raw_text": text}, root)
    assert output["semantics"]["activity"] == "stair descent"
    assert output["semantics"]["trigger_phase"] is None
    assert "TXT_TRIGGER_PHASE" not in {e["id"] for e in output["evidence"]}


@pytest.mark.parametrize("text,side,expected_spans", [
    ("右膝内侧受到压迫，下楼时最明显。绑带过紧。", "right", [("右膝", "TXT_REPORTED_SIDE_RIGHT")]),
    ("左侧膝内侧受到压迫，不是右膝。下楼时最明显。绑带过紧。", "left", [("左侧膝", "TXT_REPORTED_SIDE_LEFT")]),
    ("右膝没有不适，左膝内侧受到压迫。下楼时最明显。绑带过紧。", "left", [("左膝", "TXT_REPORTED_SIDE_LEFT")]),
    ("可能是右膝内侧。下楼时最明显。绑带过紧。", None, []),
    ("双膝内侧都受到压迫，下楼时最明显。绑带过紧。", "ambiguous",
     [("双膝", "TXT_REPORTED_SIDE_AMBIGUOUS")]),
    ("左膝与右膝内侧都受到压迫，下楼时最明显。绑带过紧。", "ambiguous",
     [("左膝", "TXT_REPORTED_SIDE_LEFT"), ("右膝", "TXT_REPORTED_SIDE_RIGHT")]),
])
def test_reported_knee_side_preserves_literal_provenance(dataset, text, side, expected_spans):
    _, sensing = implementations()
    root, cases = dataset
    output = sensing.analyze_case({**cases[0], "raw_text": text}, root)
    semantics = output["semantics"]
    assert semantics["reported_side"] == side
    spans = [span for span in semantics["spans"] if span["field"] == "reported_side"]
    assert [(text[span["start"]:span["end"]], span["evidence_id"]) for span in spans] == expected_spans


@pytest.mark.parametrize("score,level", [(0, 0), (1, 1), (2, 1), (3, 2), (5, 2), (6, 3), (16, 3), (2.5, 2), (5.5, 3)])
def test_pspi_paper_bands_and_continuous_extension(dataset, tmp_path, score, level):
    _, sensing = implementations()
    root, cases = dataset
    case = cases[0]
    shutil.copytree(root / "A24", tmp_path / "A24")
    # Split the desired hand-derived score across three <=5 intensity terms and binary AU43.
    au4, au7, au9, au43 = min(score, 5), min(max(score - 5, 0), 5), min(max(score - 10, 0), 5), int(score == 16)
    (tmp_path / case["face_au_path"]).write_text(
        "time_s,confidence,AU4,AU6,AU7,AU9,AU10,AU43\n"
        f"10,0.8,{au4},0,{au7},{au9},0,{au43}\n"
        "11,0.79,5,5,5,5,5,1\n", encoding="utf-8",
    )
    output = sensing.analyze_case(case, tmp_path)
    assert output["facial"]["pspi"] == score
    assert output["facial"]["level"] == level
    assert output["facial"]["quality"] == 0.8
    assert output["facial"]["time"] == 10


@pytest.mark.parametrize("damage", ["truncated", "missing_start", "shifted", "unordered", "overflow"])
def test_invalid_signal_fails_with_valueerror_before_feature_computation(dataset, tmp_path, damage):
    import numpy as np
    _, sensing = implementations()
    root, cases = dataset
    case = cases[0]
    shutil.copytree(root / "A24", tmp_path / "A24")
    path = tmp_path / case["signal_path"]
    signal = np.genfromtxt(path, delimiter=",", names=True)
    if damage == "truncated":
        signal = signal[:2000]
    elif damage == "missing_start":
        signal = signal[1000:]
    elif damage == "shifted":
        signal["time_s"] += 1
    elif damage == "unordered":
        signal["time_s"][[100, 101]] = signal["time_s"][[101, 100]]
    else:
        signal["emg_medial"][:] = 1e308
    np.savetxt(path, np.column_stack([signal[name] for name in signal.dtype.names]), delimiter=",",
               header="time_s,emg_medial,emg_lateral", comments="", fmt="%.8g")
    with pytest.raises(ValueError):
        sensing.analyze_case(case, tmp_path)


def test_empty_selected_window_fails_before_mean(dataset, monkeypatch):
    import numpy as np
    _, sensing = implementations()
    root, cases = dataset
    monkeypatch.setattr(sensing, "_localize", lambda case, signal: (
        {"start": 25, "end": 26, "status": "localized", "method": "invalid measured window"}, np.zeros(len(signal)), 1.0))
    with pytest.raises(ValueError, match="selected|Selected|window|interval"):
        sensing.analyze_case(cases[0], root)


@pytest.mark.parametrize("magnitude", [1e308, 1e200])
def test_overflowing_calibration_features_fail_with_valueerror(dataset, tmp_path, magnitude):
    _, sensing = implementations()
    root, cases = dataset
    shutil.copytree(root / "A24", tmp_path / "A24")
    path = tmp_path / "A24" / "calibration.json"
    calibration = json.loads(path.read_text(encoding="utf-8"))
    for reference in calibration["references"]:
        reference["log_rms_contrast_samples"] = [magnitude, magnitude]
    path.write_text(json.dumps(calibration), encoding="utf-8")
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with pytest.raises(ValueError):
            sensing.analyze_case(cases[0], tmp_path)


def grid_case(root, anchor, activations=(), face_rows=None, gains=(1, 1.8, 2.8, 4)):
    """Independent known-answer fixtures with exact, piecewise RMS gain."""
    folder = root / "GRID"
    folder.mkdir()
    time = np.arange(12000) / 1000
    medial = 0.04 * np.sin(2 * np.pi * 50 * time)
    for start, end, gain in activations:
        medial[(time >= start) & (time < end)] *= gain
    lateral = 0.03 * np.sin(2 * np.pi * 70 * time)
    np.savetxt(folder / "signal.csv", np.column_stack((time, medial, lateral)), delimiter=",",
               header="time_s,emg_medial,emg_lateral", comments="", fmt=("%.3f", "%.8f", "%.8f"))
    calibration = {"references": [
        {"label": label, "log_rms_contrast_samples": [float(np.log(gain)) - 0.03, float(np.log(gain)) + 0.03]}
        for label, gain in zip(("none", "mild", "moderate", "severe"), gains)
    ]}
    (folder / "calibration.json").write_text(json.dumps(calibration), encoding="utf-8")
    if face_rows is not None:
        (folder / "face_au.csv").write_text(
            "time_s,confidence,AU4,AU6,AU7,AU9,AU10,AU43\n" + face_rows, encoding="utf-8",
        )
    return {"case_id": "GRID", "sampling_rate_hz": 1000, "duration_s": 12,
            "signal_path": "GRID/signal.csv", "localization_mode": "candidate_grid_rms",
            "anchor": {"start": anchor[0], "end": anchor[1]} if anchor else None,
            "raw_text": "下楼梯时，左膝内侧接触处有压迫，绑带勒得太紧。",
            "video_path": "GRID/video.mp4", "frame_path": "GRID/frame.png", "frame_time_s": 5.0,
            "face_au_path": "GRID/face_au.csv" if face_rows is not None else None}


@pytest.mark.parametrize("anchor,event,gain,level,search_bounds,first_candidate,last_candidate", [
    ((4.5, 5.0), (3.0, 4.0), 1.8, 1, (3.5, 6.0), (3.0, 4.0), (5.5, 6.5)),
    ((0.4, 0.8), (0.0, 1.0), 2.8, 2, (0.0, 1.8), (0.0, 1.0), (1.5, 2.5)),
    ((11.5, 12.0), (11.0, 12.0), 4.0, 3, (10.5, 12.0), (10.0, 11.0), (11.0, 12.0)),
])
def test_candidate_grid_localizes_known_events_with_louder_outside_distractor(
    tmp_path, anchor, event, gain, level, search_bounds, first_candidate, last_candidate,
):
    _, sensing = implementations()
    case = grid_case(tmp_path, anchor, [(*event, gain), (8.0, 9.0, 10)])
    output = sensing.analyze_case(case, tmp_path)
    boundary = output["boundary"]
    assert (boundary["start"], boundary["end"]) == event
    assert boundary["status"] == "localized"
    expanded = boundary["expanded_anchor"]
    assert (expanded["start"], expanded["end"]) == search_bounds
    candidates = [(window["start"], window["end"]) for window in boundary["candidates"]]
    assert candidates[0] == first_candidate
    assert candidates[-1] == last_candidate
    assert all(right - left == 1 for left, right in candidates)
    assert all(next_left - left == 0.5 for (left, _), (next_left, _) in zip(candidates, candidates[1:]))
    assert (8.0, 9.0) not in candidates
    assert output["physiology"]["level"] == level


@pytest.mark.parametrize("anchor,gain,reason,diagnostic_level", [
    ((4.5, 5.0), 1.0, "below_activation_threshold", 0),
    ((4.5, 5.0), 1.45, "below_activation_threshold", 1),
    (None, 2.8, "anchor_missing", None),
])
def test_candidate_grid_keeps_no_event_distinct_from_event_level_inference(tmp_path, anchor, gain, reason, diagnostic_level):
    _, sensing = implementations()
    case = grid_case(tmp_path, anchor, [(4.0, 5.0, gain)], "4.5,0.99,5,5,5,5,5,1\n")
    output = sensing.analyze_case(case, tmp_path)
    boundary = output["boundary"]
    assert boundary["status"] == "no_event"
    assert (boundary["start"], boundary["end"]) == (None, None)
    assert boundary["reason_code"] == reason
    assert (boundary.get("task_prototype") or {}).get("level") == diagnostic_level
    assert output["physiology"]["severity"] is None
    assert output["facial"]["available"] is False
    assert output["reliability"]["consistency"] == "undetermined"


def test_candidate_grid_checks_face_alignment_and_conflict(tmp_path):
    _, sensing = implementations()
    case = grid_case(tmp_path, (4.5, 5), [(4.0, 5.0, 2.8)],
                     "3.99,0.99,5,5,5,5,5,1\n4.25,0.90,0,0,0,0,0,0\n5.0,0.99,5,5,5,5,5,1\n")
    output = sensing.analyze_case(case, tmp_path)
    assert output["facial"]["time"] == 4.25
    assert output["facial"]["pspi"] == 0
    assert output["facial"]["frame_url"] is None
    assert output["reliability"]["consistency"] == "conflict"
    assert output["reliability"]["paper_risk"] is True


def test_low_confidence_flags_paper_risk_even_with_supporting_face(tmp_path):
    _, sensing = implementations()
    case = grid_case(tmp_path, (4.5, 5.0), [(4.0, 5.0, 2.8)], "4.25,0.90,3,0,0,0,0,0\n",
                     gains=(1.0, 2.7, 2.8, 2.9))
    output = sensing.analyze_case(case, tmp_path)
    assert output["physiology"]["level"] == 2
    assert output["physiology"]["confidence"] < 0.6
    assert output["reliability"]["consistency"] == "supported"
    assert output["reliability"]["paper_risk"] is True
    assert output["reliability"]["physiology_confidence_threshold"] == 0.6


def test_tied_maximum_pspi_uses_earliest_qualified_sample_in_the_unshifted_window(tmp_path):
    _, sensing = implementations()
    rows = ("3.99,0.99,5,5,5,5,5,1\n4.05,0.79,5,5,5,5,5,1\n"
            "4.25,0.80,3,0,0,0,0,0\n4.75,0.99,3,0,0,0,0,0\n5.00,0.99,5,5,5,5,5,1\n")
    case = grid_case(tmp_path, (4.5, 5.0), [(4.0, 5.0, 2.8)], rows)
    face = sensing.analyze_case(case, tmp_path)["facial"]
    assert (face["time"], face["pspi"], face["quality"]) == (4.25, 3.0, 0.8)


@pytest.mark.parametrize("rows,expected_time", [
    ("3.9,0.99,nan,0,0,0,0,0\n4.1,0.5,nan,0,0,0,0,0\n4.25,0.9,3,0,0,0,0,0\n", 4.25),
    ("4.1,0.99,nan,0,0,0,0,0\n4.2,nan,3,0,0,0,0,0\n", None),
    ("", None),
])
def test_an_unscorable_facial_sample_does_not_discard_the_measured_event(tmp_path, rows, expected_time):
    _, sensing = implementations()
    case = grid_case(tmp_path, (4.5, 5.0), [(4.0, 5.0, 2.8)], rows)
    output = sensing.analyze_case(case, tmp_path)
    assert output["physiology"]["severity"] == "moderate"
    assert output["facial"]["available"] is (expected_time is not None)
    assert output["facial"]["time"] == expected_time
    assert output["reliability"]["consistency"] == ("undetermined" if expected_time is None else "supported")
    assert output["reliability"]["paper_risk"] is False
    json.dumps(output, allow_nan=False)


@pytest.mark.parametrize("times", [(4.5, 4.5), (4.5, 4.4), (4.5, 12.0)])
def test_bad_au_timestamps_are_rejected(tmp_path, times):
    _, sensing = implementations()
    face_rows = "".join(f"{time},0.90,3,0,0,0,0,0\n" for time in times)
    case = grid_case(tmp_path, (4.5, 5.0), [(4.0, 5.0, 2.8)], face_rows)
    with pytest.raises(ValueError, match="AU timestamps"):
        sensing.analyze_case(case, tmp_path)


@pytest.mark.parametrize("amplitude", [0, 0.04])
def test_flatlined_medial_signal_cannot_ground_no_discomfort(tmp_path, amplitude):
    _, sensing = implementations()
    case = grid_case(tmp_path, (4.5, 5.0))
    time = np.arange(12000) / 1000
    medial = np.full_like(time, amplitude)
    lateral = 0.03 * np.sin(2 * np.pi * 70 * time)
    np.savetxt(tmp_path / case["signal_path"], np.column_stack((time, medial, lateral)), delimiter=",",
               header="time_s,emg_medial,emg_lateral", comments="", fmt=("%.3f", "%.8f", "%.8f"))
    with pytest.raises(ValueError, match="baseline.*flat"):
        sensing.analyze_case(case, tmp_path)


def run_observed_case(root, case):
    from egra_core.storage import Storage
    from egra_core.workflow import Workflow

    store = Storage(root / "review.sqlite")
    case = {"source_kind": "synthetic", "participant": {"prior_migration": True},
            "product": {"liner_adjustable": True}, "task": "stair descent",
            "configuration": "C2", "side": "left", **case}
    return Workflow(root, store).run(case), store


@pytest.mark.parametrize("text,expected", [
    ("下楼时没有压迫，膝关节活动正常。", "NO_DISCOMFORT"),
    ("下楼时没有麻木。", "RECOVER"),
    ("下楼时没有明显不适。", "RECOVER"),
    ("下楼时没有压迫。", "RECOVER"),
    ("下楼时未感到任何不适。", "NO_DISCOMFORT"),
    ("以前左膝刺痛。现在下楼时没有任何不适。", "NO_DISCOMFORT"),
    ("", "RECOVER"),
    ("设备挺好。", "RECOVER"),
    ("下楼时左膝剧烈疼痛。", "RECOVER"),
    ("下楼梯时左膝内侧可能受到了压迫。", "RECOVER"),
    ("下楼时没有压迫，但左膝仍然疼痛。", "RECOVER"),
    ("没有压迫但膝盖发麻。", "RECOVER"),
    ("下楼时没有压迫。之前左膝的刺痛尚未消失。", "RECOVER"),
    ("下楼时没有压迫。左膝刺痛从昨天一直持续到下楼。", "RECOVER"),
    ("以前左膝刺痛至今，现在下楼时没有压迫。", "RECOVER"),
    ("以前下楼时没有压迫。", "RECOVER"),
    ("右膝没有不适。", "RECOVER"),
])
def test_inactive_signal_requires_a_current_explicit_negative_report(tmp_path, text, expected):
    case = grid_case(tmp_path, (4.5, 5.0))
    run, _ = run_observed_case(tmp_path, {**case, "raw_text": text})
    assert run["status"] == expected
    assert run["review_required"] is (expected == "RECOVER")
    assert run["analysis"]["reliability"]["risk"] is run["review_required"]
    assert run["event_package"] is None
    assert not run["requirements"]
    if expected == "NO_DISCOMFORT":
        report = run["analysis"]["semantics"]["discomfort_report"]
        assert report["status"] == "explicitly_denied"
        for span in report["spans"]:
            assert text[span["start"]:span["end"]] == span["text"]


@pytest.mark.parametrize("task", [None, "level walking"])
def test_task_negative_cannot_bypass_the_recorded_task(tmp_path, task):
    case = grid_case(tmp_path, (4.5, 5.0))
    run, _ = run_observed_case(tmp_path, {**case, "task": task, "raw_text": "下楼时没有任何不适。"})
    assert run["status"] == "RECOVER"
    assert run["review_required"]


def test_activity_elsewhere_in_recording_precludes_a_task_wide_negative(tmp_path):
    case = grid_case(tmp_path, (4.5, 5.0), [(8.0, 9.0, 4.0)])
    run, _ = run_observed_case(tmp_path, {**case, "raw_text": "下楼时没有任何不适。"})
    assert run["status"] == "RECOVER"
    boundary = run["analysis"]["boundary"]
    assert boundary["start"] is None and boundary["end"] is None
    assert boundary["task_peak"]["start"] == 8


@pytest.mark.parametrize("task,reported", [
    ("level walking", "平地行走"), ("stair ascent", "上楼梯"),
    ("sit-to-stand", "从坐位起立"), ("stair descent", "下台阶"),
])
def test_explicit_study_activity_reaches_a_confirmable_draft_and_stays_distinct_from_phase(tmp_path, task, reported):
    from egra_core.requirements import is_confirmable_snapshot
    case = grid_case(tmp_path, (4.5, 5.0), [(4.0, 5.0, 2.8)], "4.25,0.96,3,0,0,0,0,0\n")
    text = f"{reported}时，左膝内侧有压迫，绑带太紧。"
    run, store = run_observed_case(tmp_path, {**case, "task": task, "raw_text": text})
    assert run["status"] == "VALID", run["recovery_reasons"]
    assert is_confirmable_snapshot(store.get_run(run["run_id"]))
    event = run["evidence_contract"]
    assert event["context"]["activity"]["value"] == task
    assert event["observations"]["TXT_ACTIVITY"]["quote"] == reported
    assert event["fields"]["trigger_phase"]["value"] is None


@pytest.mark.parametrize("text,activity,denied", [
    ("以前下楼时不适，现在平地步行时未感到任何不适。", "level walking", True),
    ("上台阶时没有任何不适。", "stair ascent", True),
    ("从坐位起立时未感到任何不适。", "sit-to-stand", True),
    ("平地行走时没有任何不适，上楼时没有任何不适。", None, False),
    ("上楼还是下楼时左膝内侧有压迫。", None, False),
    ("可能在平地行走时有压迫。", None, False),
    ("以前上楼时有压迫。", None, False),
    ("没有上楼，膝内侧有压迫。", None, False),
])
def test_study_activity_requires_one_current_task_and_preserves_explicit_denial(text, activity, denied):
    from egra_core.report_semantics import extract_report
    semantics, evidence = extract_report(text, "left")
    assert semantics["activity"] == activity
    assert (semantics["discomfort_report"]["status"] == "explicitly_denied") is denied
    assert sum(item["id"] == "TXT_ACTIVITY" for item in evidence) == int(activity is not None)


def test_negative_with_two_explicit_tasks_cannot_be_applied_to_the_recorded_task(tmp_path):
    case = grid_case(tmp_path, (4.5, 5.0))
    run, _ = run_observed_case(tmp_path, {**case, "task": "level walking",
                                          "raw_text": "平地行走时没有任何不适，上楼时没有任何不适。"})
    assert run["status"] == "RECOVER" and run["event_package"] is None


def test_legacy_positive_replay_uses_its_original_single_task_vocabulary():
    from egra_core.report_semantics import extract_report
    text = "下楼梯或平地行走时，左膝内侧受压迫，绑带太紧。"
    assert extract_report(text, "left")[0]["activity"] is None
    assert extract_report(text, "left", legacy_activity=True)[0]["activity"] == "stair descent"


@pytest.mark.parametrize("text,expected", [
    ("下楼梯时，左膝内侧接触处的压迫已消失，绑带太紧的问题已解决。", "RECOVER"),
    ("以前下楼梯时，左膝内侧接触处有压迫，绑带太紧。现在膝关节活动正常。", "RECOVER"),
    ("下楼梯时，左膝内侧接触处有压迫，绑带太紧的问题已解决。", "RECOVER"),
    ("下楼梯时，左膝内侧接触处有压迫，绑带太紧。现在这些症状都消失了。", "RECOVER"),
    ("下楼梯时，左膝内侧接触处有压迫，绑带太紧。现在完全恢复了。", "RECOVER"),
    ("下楼梯时，左膝内侧接触处有压迫，绑带太紧。现在只剩刺痛。", "RECOVER"),
    ("下楼梯时，左膝内侧接触处受过压迫，绑带太紧，调整之后没有再发生。", "RECOVER"),
    ("下楼梯时，左膝内侧接触处有压迫。调整之后左膝内侧仍有压迫，绑带过紧。", "VALID"),
    ("下楼梯时，左膝内侧接触处的压迫是上次佩戴时出现的，本次绑带太紧。", "RECOVER"),
    ("以前左膝内侧没有压迫。现在下楼梯时，左膝内侧接触处有压迫，绑带太紧。", "VALID"),
])
def test_current_event_requires_current_pressure_and_strap_evidence(tmp_path, text, expected):
    case = grid_case(tmp_path, (4.5, 5.0), [(4.0, 5.0, 2.8)], "4.25,0.96,3,0,0,0,0,0\n")
    run, store = run_observed_case(tmp_path, {**case, "raw_text": text})
    assert run["status"] == expected
    if expected == "RECOVER":
        assert not run["requirements"]
        with pytest.raises(ValueError, match="VALID"):
            store.confirm(run["run_id"], "confirm")


def test_unlocalized_sustained_rms_keeps_coarse_anchor_diagnostic_only(tmp_path):
    case = grid_case(tmp_path, (4, 8))
    del case["localization_mode"]
    t = np.arange(12000) / 1000
    amplitude = np.where((t >= 4) & (t < 8), 0.155, 0.06 + 0.048 * np.sin(2 * np.pi * t / 2.5))
    signal = amplitude * np.sin(2 * np.pi * 85 * t)
    np.savetxt(tmp_path / case["signal_path"], np.column_stack((t, signal, signal)), delimiter=",",
               header="time_s,emg_medial,emg_lateral", comments="", fmt="%.8f")
    run, store = run_observed_case(tmp_path, case)
    assert run["status"] == "RECOVER"
    boundary = run["analysis"]["boundary"]
    assert boundary["coarse_anchor"] == case["anchor"]
    assert (boundary["start"], boundary["end"]) == (None, None)
    assert boundary["reason_code"] == "no_sustained_activation"
    assert run["analysis"]["physiology"]["severity"] is None
    assert run["event_package"] is None
    assert run["analysis"]["chart"]["times"]
    with pytest.raises(ValueError, match="VALID"):
        store.confirm(run["run_id"], "confirm")
