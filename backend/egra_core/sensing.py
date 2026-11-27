"""Offline measured sensing for a synthetic demo, not a clinical classifier.

Inputs: manifest metadata, signal.csv, optional face_au.csv, calibration.json.
Generation ground truth is deliberately never loaded here.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

import numpy as np
from scipy.ndimage import uniform_filter1d


LABELS = ("none", "mild", "moderate", "severe")
RMS_FLOOR = 1e-8
PHYSIOLOGY_CONFIDENCE_THRESHOLD = 0.60


def _path(root: Path, relative: str) -> Path:
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Evidence path must remain inside dataset root")
    return path


def _read_csv(path: Path, required: tuple[str, ...]) -> np.ndarray:
    data = np.atleast_1d(np.genfromtxt(path, delimiter=",", names=True))
    if data.dtype.names is None or any(name not in data.dtype.names for name in required):
        raise ValueError(f"Invalid CSV columns: {path.name}")
    if len(data) == 0 or any(not np.isfinite(data[name]).all() for name in required):
        raise ValueError(f"Empty or non-finite evidence: {path.name}")
    return data


def _anchor_bounds(anchor: dict, duration: float) -> tuple[float, float]:
    if not isinstance(anchor, dict):
        raise ValueError("Invalid coarse anchor")
    start, end = float(anchor["start"]), float(anchor["end"])
    if not 0 <= start < end <= duration:
        raise ValueError("Invalid coarse anchor")
    return start, end


def _baseline_threshold(rms: np.ndarray, rest: np.ndarray) -> tuple[float, float]:
    baseline = float(np.median(rms[rest]))
    deviation = float(np.median(np.abs(rms[rest] - baseline)))
    return baseline, max(baseline * 1.5, baseline + 5 * deviation, RMS_FLOOR)


def _sample_rms(samples: np.ndarray) -> float:
    if not len(samples):
        raise ValueError("Selected signal interval is empty")
    try:
        with np.errstate(over="raise", invalid="raise"):
            result = float(np.sqrt(np.mean(samples**2)))
    except FloatingPointError as exc:
        raise ValueError("Signal cannot produce finite physiological features") from exc
    if not np.isfinite(result):
        raise ValueError("Signal cannot produce finite physiological features")
    return result


def _candidate_grid(case: dict, data: np.ndarray, rms: np.ndarray, rate: int, duration: float) -> tuple[dict, float | None, bool]:
    method = "Anchor-constrained candidate grid; maximum baseline-normalized medial sEMG RMS"
    boundary = {"start": None, "end": None, "status": "no_event", "method": method,
                "window_length_s": 1.0, "stride_s": 0.5, "anchor_expansion_s": 1.0,
                "expanded_anchor": None, "candidates": []}
    if case.get("anchor") is None:
        boundary["reason_code"] = "anchor_missing"
        return boundary, None, False

    start, end = _anchor_bounds(case["anchor"], duration)
    search_start, search_end = max(0.0, start - 1.0), min(duration, end + 1.0)
    boundary["expanded_anchor"] = {"start": search_start, "end": search_end}
    times, medial = data["time_s"], data["emg_medial"]
    # Keep centered RMS windows away from the excluded interval and recording edges.
    rest = ((times > 0.25) & (times < search_start - 0.125)) | (
        (times >= search_end + 0.125) & (times < times[-1] - 0.25)
    )
    if rest.sum() < max(1, round(rate * 0.25)):
        raise ValueError("No adequate baseline outside the expanded search interval")
    if np.ptp(medial[rest]) <= RMS_FLOOR:
        raise ValueError("Medial EMG baseline is flat or below the synthetic amplitude floor")
    baseline, threshold = _baseline_threshold(rms, rest)
    boundary["activation_threshold_rms"] = threshold

    # Windows belong to the task's grid and are eligible on positive-duration overlap.
    for step in range(int((duration - 1.0) / 0.5) + 1):
        left = step * 0.5
        right = left + 1.0
        if left < search_end and right > search_start:
            first, stop = np.searchsorted(times, [left, right])
            amplitude = _sample_rms(medial[first:stop])
            boundary["candidates"].append({"start": left, "end": right, "rms": amplitude,
                                           "normalized_rms": amplitude / max(baseline, RMS_FLOOR)})
    if not boundary["candidates"]:
        raise ValueError("Expanded search interval contains no full candidate window")
    best = max(boundary["candidates"], key=lambda item: item["normalized_rms"])
    boundary["best_candidate"] = best
    if best["rms"] <= threshold:
        boundary["reason_code"] = "below_activation_threshold"
        return boundary, baseline, False
    boundary.update(start=best["start"], end=best["end"], status="localized")
    return boundary, baseline, True


def _localize(case: dict, data: np.ndarray) -> tuple[dict, np.ndarray, float | None, bool]:
    times, signal = data["time_s"], data["emg_medial"]
    rate = int(case["sampling_rate_hz"])
    if rate <= 0 or len(times) < rate or not np.all(np.diff(times) > 0):
        raise ValueError("Signal requires a positive sampling rate and ordered samples")
    if not np.allclose(np.diff(times), 1 / rate, atol=1e-6):
        raise ValueError("Signal timestamps do not match declared sampling rate")
    duration = float(case["duration_s"])
    # CSV samples describe [0, duration): the final sample is one period before the end.
    if (not np.isfinite(duration) or duration <= 0
            or not np.isclose(times[0], 0, rtol=0, atol=1e-6)
            or not np.isclose(times[-1] + 1 / rate, duration, rtol=0, atol=1e-6)):
        raise ValueError("Signal timestamps do not cover the full declared duration")
    try:
        with np.errstate(over="raise", invalid="raise"):
            rms = np.sqrt(np.maximum(uniform_filter1d(signal**2, size=max(1, round(rate * 0.25)), mode="nearest"), 0))
    except FloatingPointError as exc:
        raise ValueError("Signal cannot produce finite RMS features") from exc
    if not np.isfinite(rms).all():
        raise ValueError("Signal cannot produce finite RMS features")
    if case.get("localization_mode") == "candidate_grid_rms":
        boundary, baseline, localized = _candidate_grid(case, data, rms, rate, duration)
        return boundary, rms, baseline, localized

    start, end = _anchor_bounds(case["anchor"], duration)
    rest = ((times > 0.25) & (times < start)) | ((times > end) & (times < times[-1] - 0.25))
    if not rest.any():
        raise ValueError("No baseline outside coarse anchor")
    baseline, threshold = _baseline_threshold(rms, rest)
    above = (rms > threshold) & (times >= start) & (times <= end)
    changes = np.diff(np.concatenate(([False], above, [False])).astype(int))
    starts, stops = np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)
    valid = [(left, right) for left, right in zip(starts, stops) if right - left >= rate * 0.25]
    if not valid:
        return {"start": start, "end": end, "method": "RMS: no sustained baseline contrast; coarse anchor retained for review"}, rms, baseline, False
    left, right = max(valid, key=lambda pair: pair[1] - pair[0])
    return {"start": round(float(times[left]), 3), "end": round(float(times[right - 1] + 1 / rate), 3),
            "method": "250 ms RMS; longest >=250 ms segment above max(1.5x rest baseline, baseline+5 MAD) inside coarse anchor"}, rms, baseline, True


def _severity(calibration: dict, log_contrast: float) -> dict:
    if not np.isfinite(log_contrast):
        raise ValueError("Non-finite physiological contrast feature")
    refs = {row["label"]: row for row in calibration["references"]}
    log_likelihoods = []
    for label in LABELS:
        samples = np.asarray(refs[label]["log_rms_contrast_samples"], dtype=float)
        if len(samples) < 2 or not np.isfinite(samples).all():
            raise ValueError("Invalid synthetic calibration references")
        # A declared minimum spread prevents overconfident probabilities from small synthetic samples.
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                mean, spread = float(samples.mean()), max(float(samples.std(ddof=1)), 0.16)
                likelihood = -0.5 * ((log_contrast - mean) / spread)**2 - np.log(spread)
        except (FloatingPointError, OverflowError) as exc:
            raise ValueError("Non-finite synthetic calibration features") from exc
        if not np.isfinite([mean, spread]).all():
            raise ValueError("Non-finite synthetic calibration features")
        log_likelihoods.append(likelihood)
    if not np.isfinite(log_likelihoods).all():
        raise ValueError("Non-finite synthetic class likelihoods")
    weights = np.exp(np.asarray(log_likelihoods) - max(log_likelihoods))
    probabilities = weights / weights.sum()
    if not np.isfinite(probabilities).all():
        raise ValueError("Non-finite synthetic class probabilities")
    level = int(np.argmax(probabilities))
    return {"severity": LABELS[level], "level": level, "confidence": float(probabilities[level]),
            "method": "Synthetic demo Gaussian prototype classifier from independent synthetic RMS references; equal priors, spread floor 0.16; no clinical training",
            "class_probabilities": {label: float(probabilities[index]) for index, label in enumerate(LABELS)},
            "feature_log_rms_contrast": log_contrast}


def _classify_window(case: dict, data_root: Path, amplitude: float, baseline: float) -> dict:
    contrast = float(np.log(max(amplitude, RMS_FLOOR) / max(baseline, RMS_FLOOR)))
    calibration_path = _path(data_root, f"{case['case_id']}/calibration.json")
    calibration = json.loads(calibration_path.read_text(encoding="utf-8"))
    return _severity(calibration, contrast)


def _facial(case: dict, root: Path, boundary: dict) -> dict:
    result = {"available": False, "frame_url": None, "video_url": f"/datasets/{case['video_path']}",
              "frame_time_s": None, "pspi": None, "quality": None, "time": None, "level": None,
              "method": "Synthetic AU trace: PSPI=AU4+max(AU6,AU7)+max(AU9,AU10)+AU43; confidence>=0.8; paper integer bands 0/1-2/3-5/6-16; continuous extension 0/(0,2]/(2,5]/(5,16]; schematic media, no clinical validation"}
    if not case.get("face_au_path") or boundary["start"] is None:
        return result
    face = _read_csv(_path(root, case["face_au_path"]), ("time_s", "confidence", "AU4", "AU6", "AU7", "AU9", "AU10", "AU43"))
    times = face["time_s"]
    if times[0] < 0 or times[-1] >= float(case["duration_s"]) or np.any(np.diff(times) <= 0):
        raise ValueError("AU timestamps must increase strictly within task duration")
    good = (face["confidence"] >= 0.8) & (face["confidence"] <= 1)
    good &= (times >= boundary["start"]) & (times < boundary["end"])
    good &= np.isin(face["AU43"], (0, 1))
    for action_unit in ("AU4", "AU6", "AU7", "AU9", "AU10"):
        good &= (face[action_unit] >= 0) & (face[action_unit] <= 5)
    eligible = face[good]
    if len(eligible) == 0:
        return result
    scores = eligible["AU4"] + np.maximum(eligible["AU6"], eligible["AU7"]) + np.maximum(eligible["AU9"], eligible["AU10"]) + eligible["AU43"]
    index = int(np.argmax(scores))
    score, selected = float(scores[index]), eligible[index]
    # Preserve paper integer bands; continuous synthetic intensities extend their upper bounds.
    level = 0 if score == 0 else int(np.searchsorted([2.0, 5.0], score, side="left")) + 1
    result.update(available=True, pspi=score,
                  quality=float(selected["confidence"]), time=float(selected["time_s"]), level=level,
                  severity_mapping="Paper integer PSPI bands: 0 none, 1-2 mild, 3-5 moderate, 6-16 severe; synthetic continuous extension: 0 / (0,2] / (2,5] / (5,16]; no clinical validation")
    # Earlier generated manifests omit the field and document a 12-second still.
    frame_time = case.get("frame_time_s", 12.0)
    frame_path = case.get("frame_path")
    if frame_path and frame_time is not None and abs(result["time"] - float(frame_time)) <= 1e-6:
        if _path(root, frame_path).is_file():
            result.update(frame_url=f"/datasets/{frame_path}", frame_time_s=float(frame_time))
    return result


def _semantics(text: str) -> tuple[dict, list[dict]]:
    lexicon = (
        ("location", "medial knee contact", ("内侧接触处", "膝内侧", "内侧接触")),
        ("sensation", "pressure", ("压迫", "勒痛", "压痛")),
        ("activity", "stair descent", ("下楼梯", "下楼", "下台阶")),
        ("factor", "strap pressure", ("绑带勒得太紧", "绑带过紧", "绑带勒紧", "绑带太紧", "绑带压迫",
                                      "束带勒得太紧", "束带过紧", "束带勒紧", "束带太紧", "束带压迫")),
        ("trigger_phase", "weight bearing", ("承重", "负重")),
        ("reported_side", "left", ("左膝", "左侧膝")),
        ("reported_side", "right", ("右膝", "右侧膝")),
        ("reported_side", "ambiguous", ("双膝", "两膝", "双侧膝")),
    )
    result = {field: None for field, _, _ in lexicon}
    result["spans"] = []
    evidence = []
    clauses = [(clause.start(), clause.group()) for clause in re.finditer(r"[^，,。；;！？!?\n]+[？?]?", text)]
    qualifiers = re.compile(r"不(?!适)|没|未|无|否认|并非|可能|似乎|好像|也许|或许|疑似|是否|难以|非\s*$")
    uncertain_suffix = re.compile(r"\s*(?:不确定|不清楚|无法确认|存疑|还是|或是|吗|[？?])")
    unsymptomatic_side = re.compile(
        r"\s*盖?(?:的?(?:内侧|外侧))?\s*(?:(?:没有(?:出现)?|并无|未出现|未感到|无)(?:明显)?(?:不适|疼痛|压迫|压痛|勒痛)|不[疼痛])"
    )
    for field, value, phrases in lexicon:
        matches = [(offset, clause, hit) for phrase in phrases for offset, clause in clauses
                   for hit in re.finditer(re.escape(phrase), clause)]
        if field in {"sensation", "factor"}:
            relevant = [clause for _, clause, _ in matches] if field == "sensation" else [
                clause for _, clause in clauses if any(strap in clause for strap in ("绑带", "束带"))
                and any(cue in clause for cue in ("紧", "勒", "压迫", "压痛"))
            ]
            if any(qualifiers.search(clause) or clause.endswith(("?", "？")) for clause in relevant):
                continue
        else:
            # Scope uncertainty near contextual phrases. It can qualify a symptom later in the clause.
            affirmed = [(offset, clause, hit) for offset, clause, hit in matches
                        if not qualifiers.search(clause[:hit.start()])
                        and not uncertain_suffix.match(clause[hit.end():])
                        and (field != "reported_side" or not unsymptomatic_side.match(clause[hit.end():]))]
            if field != "reported_side" and len(affirmed) != len(matches):
                continue
            matches = affirmed
        if not matches:
            continue
        offset, _, hit = matches[0]
        identifier = f"TXT_{field.upper()}"
        if field == "reported_side":
            identifier += f"_{value.upper()}"
        span = {"field": field, "text": hit.group(), "start": offset + hit.start(), "end": offset + hit.end(),
                "evidence_id": identifier}
        result[field] = "ambiguous" if field == "reported_side" and result[field] else value
        result["spans"].append(span)
        evidence.append({"id": identifier, "modality": "text", "description": f"Controlled Chinese lexicon: {field}",
                         "value": {"normalized": value, "span": span}})
    return result, evidence


def analyze_case(case: dict, data_root: Path) -> dict:
    """Compute aligned sensing from observed files plus independent references only."""
    signal = _read_csv(_path(data_root, case["signal_path"]), ("time_s", "emg_medial", "emg_lateral"))
    boundary, rms, baseline, localized = _localize(case, signal)
    no_event = boundary.get("status") == "no_event"
    active_rms, log_contrast = None, None
    if no_event:
        physiology = {"severity": None, "level": None, "confidence": 0, "class_probabilities": {},
                      "feature_log_rms_contrast": None, "method": "No localized event for physiological classification"}
        if boundary["reason_code"] == "below_activation_threshold":
            prototype = _classify_window(case, data_root, boundary["best_candidate"]["rms"], baseline)
            boundary["task_prototype"] = {key: prototype[key] for key in ("level", "severity", "confidence", "method")}
    else:
        selected = (signal["time_s"] >= boundary["start"]) & (signal["time_s"] < boundary["end"])
        active_rms = _sample_rms(signal["emg_medial"][selected])
        physiology = _classify_window(case, data_root, active_rms, baseline)
        log_contrast = physiology["feature_log_rms_contrast"]
    facial = _facial(case, data_root, boundary)
    semantics, text_evidence = _semantics(case.get("raw_text", ""))
    reasons = []
    if no_event:
        consistency = "undetermined"
        reasons.append("No event localized: " + boundary["reason_code"].replace("_", " ") + ".")
    elif not facial["available"]:
        consistency = "undetermined"
        reasons.append("Facial evidence is absent or has no qualified AU samples in the measured window; review required.")
    elif abs(physiology["level"] - facial["level"]) <= 1:
        consistency = "supported"
    else:
        consistency = "conflict"
        reasons.append("Synthetic physiological and facial severity levels differ by more than one level.")
    if not localized and not no_event:
        reasons.append("No sustained RMS activation found; retained coarse anchor requires review.")
    low_confidence = physiology["confidence"] < PHYSIOLOGY_CONFIDENCE_THRESHOLD
    if low_confidence and physiology["level"] is not None:
        reasons.append(f"Synthetic physiological prototype confidence is below the {PHYSIOLOGY_CONFIDENCE_THRESHOLD:.2f} demo threshold.")
    missing = [field for field in ("location", "sensation", "activity", "factor") if semantics[field] is None]
    if missing:
        reasons.append("Unknown text fields: " + ", ".join(missing))
    indices = np.linspace(0, len(signal) - 1, min(1200, len(signal)), dtype=int)
    chart = {"times": [round(float(v), 3) for v in signal["time_s"][indices]],
             "raw": [round(float(v), 7) for v in signal["emg_medial"][indices]],
             "rms": [round(float(v), 7) for v in rms[indices]], "channel": "emg_medial", "sampling_rate_hz": int(case["sampling_rate_hz"])}
    evidence = [
        {"id": "EMG_WINDOW", "modality": "physiology", "description": "Synthetic EMG localization result", "value": boundary},
        {"id": "EMG_SEVERITY", "modality": "physiology", "description": "Independent synthetic reference prototype inference",
         "value": {"severity": physiology["severity"], "level": physiology["level"], "confidence": physiology["confidence"],
                   "baseline_rms": baseline, "active_rms": active_rms, "log_rms_contrast": log_contrast}},
        {"id": "FACE_PSPI", "modality": "facial", "description": "Confidence-gated synthetic AU PSPI; media are schematic illustrations", "value": facial},
    ] + text_evidence
    return {"boundary": boundary, "physiology": physiology, "facial": facial, "semantics": semantics,
            "reliability": {"consistency": consistency, "risk": bool(reasons), "reasons": reasons,
                            "paper_risk": low_confidence or consistency == "conflict",
                            "physiology_confidence_threshold": PHYSIOLOGY_CONFIDENCE_THRESHOLD},
            "chart": chart, "evidence": evidence}
