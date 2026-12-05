"""Offline measured sensing for a synthetic demo, not a clinical classifier.

Inputs: manifest metadata, signal.csv, optional face_au.csv, calibration.json.
Generation ground truth is deliberately never loaded here.
"""
from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import numpy as np
from scipy.ndimage import uniform_filter1d

from .dataset import SensingInputs, dataset_path
from .evidence import (LABELS, PHYSIOLOGY_CONFIDENCE_THRESHOLD, event_risk, modality_consistency, pspi_level,
                       supports_task_negative)
from .report_semantics import extract_report


RMS_FLOOR = 1e-8


def _read_csv(inputs: SensingInputs, relative: str, required: tuple[str, ...]) -> np.ndarray:
    data = np.atleast_1d(np.genfromtxt(BytesIO(inputs.read(relative)), delimiter=",", names=True))
    if data.dtype.names is None or any(name not in data.dtype.names for name in required):
        raise ValueError(f"Invalid CSV columns: {relative}")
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


def _candidate_grid(case: dict, data: np.ndarray, rms: np.ndarray, rate: int, duration: float) -> tuple[dict, float | None]:
    method = "Anchor-constrained candidate grid; maximum baseline-normalized medial sEMG RMS"
    boundary = {"start": None, "end": None, "status": "no_event", "method": method,
                "window_length_s": 1.0, "stride_s": 0.5, "anchor_expansion_s": 1.0,
                "expanded_anchor": None, "candidates": []}
    if case.get("anchor") is None:
        boundary["reason_code"] = "anchor_missing"
        return boundary, None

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

    def measured_window(left):
        right = left + 1.0
        first, stop = np.searchsorted(times, [left, right])
        amplitude = _sample_rms(medial[first:stop])
        return {"start": left, "end": right, "rms": amplitude, "normalized_rms": amplitude / max(baseline, RMS_FLOOR)}

    # Only overlapping grid windows localize events. A negative about the whole
    # task additionally requires a quiet recording outside the search interval.
    peak = None
    for step in range(int((duration - 1.0) / 0.5) + 1):
        window = measured_window(step * 0.5)
        if peak is None or window["rms"] > peak["rms"]:
            peak = window
        if window["start"] < search_end and window["end"] > search_start:
            boundary["candidates"].append(window)
    if not boundary["candidates"]:
        raise ValueError("Expanded search interval contains no full candidate window")
    best = max(boundary["candidates"], key=lambda item: item["normalized_rms"])
    boundary["best_candidate"] = best
    if best["rms"] <= threshold:
        if window["end"] < duration:
            peak = max(peak, measured_window(duration - 1.0), key=lambda item: item["rms"])
        boundary["task_peak"] = peak
        boundary["reason_code"] = "outside_anchor_activation" if peak["rms"] > threshold else "below_activation_threshold"
        return boundary, baseline
    boundary.update(start=best["start"], end=best["end"], status="localized")
    return boundary, baseline


def _localize(case: dict, data: np.ndarray) -> tuple[dict, np.ndarray, float | None]:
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
        boundary, baseline = _candidate_grid(case, data, rms, rate, duration)
        return boundary, rms, baseline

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
        return {"start": None, "end": None, "status": "no_event", "reason_code": "no_sustained_activation",
                "coarse_anchor": {"start": start, "end": end}, "baseline_rms": baseline,
                "activation_threshold_rms": threshold,
                "method": "No sustained RMS activation inside the supplied coarse anchor"}, rms, baseline
    left, right = max(valid, key=lambda pair: pair[1] - pair[0])
    return {"status": "localized", "start": round(float(times[left]), 3), "end": round(float(times[right - 1] + 1 / rate), 3),
            "method": "250 ms RMS; longest >=250 ms segment above max(1.5x rest baseline, baseline+5 MAD) inside coarse anchor"}, rms, baseline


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


def _classify_window(case: dict, inputs: SensingInputs, amplitude: float, baseline: float) -> dict:
    contrast = float(np.log(max(amplitude, RMS_FLOOR) / max(baseline, RMS_FLOOR)))
    calibration = json.loads(inputs.read(f"{case['case_id']}/calibration.json").decode("utf-8"))
    return _severity(calibration, contrast)


def _facial(case: dict, inputs: SensingInputs, boundary: dict) -> dict:
    result = {"available": False, "frame_url": None, "video_url": f"/datasets/{case['video_path']}",
              "frame_time_s": None, "pspi": None, "quality": None, "time": None, "level": None,
              "method": "Synthetic AU trace: PSPI=AU4+max(AU6,AU7)+max(AU9,AU10)+AU43; confidence>=0.8; paper integer bands 0/1-2/3-5/6-16; continuous extension 0/(0,2]/(2,5]/(5,16]; schematic media, no clinical validation"}
    if not case.get("face_au_path") or boundary["start"] is None:
        return result
    face = _read_csv(inputs, case["face_au_path"], ("time_s", "confidence", "AU4", "AU6", "AU7", "AU9", "AU10", "AU43"))
    times = face["time_s"]
    if len(times) == 0:
        return result
    if (not np.isfinite(times).all() or times[0] < 0 or times[-1] >= float(case["duration_s"])
            or np.any(np.diff(times) <= 0)):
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
    level = pspi_level(score)
    result.update(available=True, pspi=score,
                  quality=float(selected["confidence"]), time=float(selected["time_s"]), level=level,
                  severity_mapping="Paper integer PSPI bands: 0 none, 1-2 mild, 3-5 moderate, 6-16 severe; synthetic continuous extension: 0 / (0,2] / (2,5] / (5,16]; no clinical validation")
    # Earlier generated manifests omit the field and document a 12-second still.
    frame_time = case.get("frame_time_s", 12.0)
    frame_path = case.get("frame_path")
    if frame_path and frame_time is not None and abs(result["time"] - float(frame_time)) <= 1e-6:
        if dataset_path(inputs.root, frame_path).is_file():
            result.update(frame_url=f"/datasets/{frame_path}", frame_time_s=float(frame_time))
    return result


def analyze_case(case: dict, data_root: Path, *, input_sha256: dict | None = None) -> dict:
    """Compute aligned sensing from observed files plus independent references only."""
    inputs = SensingInputs(data_root, input_sha256)
    signal_columns = ("time_s", "emg_medial", "emg_lateral")
    signal = _read_csv(inputs, case["signal_path"], signal_columns)
    if not len(signal) or any(not np.isfinite(signal[name]).all() for name in signal_columns):
        raise ValueError(f"Empty or non-finite evidence: {case['signal_path']}")
    boundary, rms, baseline = _localize(case, signal)
    no_event = boundary.get("status") == "no_event"
    active_rms, log_contrast = None, None
    if no_event:
        physiology = {"severity": None, "level": None, "confidence": 0, "class_probabilities": {},
                      "feature_log_rms_contrast": None, "method": "No localized event for physiological classification"}
        if boundary["reason_code"] == "below_activation_threshold":
            prototype = _classify_window(case, inputs, boundary["task_peak"]["rms"], baseline)
            boundary["task_prototype"] = {key: prototype[key] for key in ("level", "severity", "confidence", "method")}
    else:
        selected = (signal["time_s"] >= boundary["start"]) & (signal["time_s"] < boundary["end"])
        active_rms = _sample_rms(signal["emg_medial"][selected])
        physiology = _classify_window(case, inputs, active_rms, baseline)
        log_contrast = physiology["feature_log_rms_contrast"]
    facial = _facial(case, inputs, boundary)
    semantics, text_evidence = extract_report(case.get("raw_text", ""), case.get("side"))
    negative = supports_task_negative(case, boundary, semantics, text_evidence)
    reasons = []
    consistency = modality_consistency(physiology, facial)
    if no_event:
        if not negative:
            reasons.append("No event localized: " + boundary["reason_code"].replace("_", " ") + ".")
            if boundary.get("task_prototype", {}).get("level") == 0:
                reasons.append("The report does not corroborate a current task-level negative.")
    elif not facial["available"]:
        reasons.append("Facial evidence is absent or has no qualified AU samples in the measured window; review required.")
    elif consistency == "conflict":
        reasons.append("Synthetic physiological and facial severity levels differ by more than one level.")
    low_confidence = physiology["level"] is not None and physiology["confidence"] < PHYSIOLOGY_CONFIDENCE_THRESHOLD
    if low_confidence:
        reasons.append(f"Synthetic physiological prototype confidence is below the {PHYSIOLOGY_CONFIDENCE_THRESHOLD:.2f} demo threshold.")
    missing = [field for field in ("location", "sensation", "activity", "factor") if semantics[field] is None]
    if missing and not no_event:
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
                            "paper_risk": not no_event and event_risk(
                                physiology["confidence"], consistency, PHYSIOLOGY_CONFIDENCE_THRESHOLD),
                            "physiology_confidence_threshold": PHYSIOLOGY_CONFIDENCE_THRESHOLD},
            "chart": chart, "evidence": evidence}
