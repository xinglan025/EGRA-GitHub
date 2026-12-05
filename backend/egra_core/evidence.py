"""Bind event fields to aligned observations and their current task context."""
from bisect import bisect_left
from math import isfinite

from .context import participant_design_issues
from .report_semantics import TASK_PHRASES


LABELS = ("none", "mild", "moderate", "severe")
PHYSIOLOGY_CONFIDENCE_THRESHOLD = 0.60
TEXT_FIELDS = {
    "location": ("location", ()),
    "sensation": ("sensation", ()),
    "activity": ("activity", ("task", "boundary")),
    "trigger_phase": ("trigger_phase", ("task", "boundary")),
    "contributing_factor": ("factor", ("configuration",)),
}
EXPECTED_SEMANTICS = {
    "location": "medial knee contact",
    "sensation": "pressure",
    "factor": "strap pressure",
}


def expected_event_semantics(task, legacy_policy):
    activity = "stair descent" if legacy_policy else task
    return {**EXPECTED_SEMANTICS, "activity": activity if isinstance(activity, str) and activity in TASK_PHRASES else None}


def supports_task_negative(case, boundary, semantics, evidence):
    """Require independent physiological and explicit, current textual support."""
    prototype = boundary.get("task_prototype") or {}
    report = semantics.get("discomfort_report") or {}
    confidence = prototype.get("confidence")
    task = case.get("task")
    refs = {item["id"]: item for item in evidence}
    spans = report.get("spans") or []
    return (boundary.get("status") == "no_event" and boundary.get("reason_code") == "below_activation_threshold"
            and type(prototype.get("level")) is int and prototype["level"] == 0 and prototype.get("severity") == "none"
            and type(confidence) in (float, int) and PHYSIOLOGY_CONFIDENCE_THRESHOLD <= confidence <= 1
            and isinstance(task, str) and task in TASK_PHRASES and semantics.get("activity") in (None, task)
            and semantics.get("sensation") is None
            and report.get("status") == "explicitly_denied" and bool(spans)
            and all(_literal_span(span, case["raw_text"], refs) for span in spans))


def modality_consistency(physiology, facial):
    if physiology.get("level") is None or not facial.get("available"):
        return "undetermined"
    return "supported" if abs(physiology["level"] - facial["level"]) <= 1 else "conflict"


def event_risk(confidence, consistency, threshold):
    """Equation 9 applies to a classified event, including undetermined facial support."""
    return confidence < threshold or consistency == "conflict"


def pspi_level(score):
    """Table 5 integer bands, extended to continuous synthetic AU intensities."""
    return bisect_left((0, 2, 5), score)


def empty_analysis():
    """Finite, serializable analysis for a run whose required inputs failed."""
    return {
        "boundary": {"start": None, "end": None, "method": "unavailable"},
        "physiology": {"severity": None, "level": None, "confidence": 0, "method": "unavailable",
                       "class_probabilities": {}},
        "facial": {"available": False, "pspi": None, "quality": None, "frame_url": None},
        "semantics": dict.fromkeys((*EXPECTED_SEMANTICS, "activity", "spans")),
        "reliability": {"consistency": "undetermined", "risk": True, "reasons": []},
        "chart": {"times": [], "raw": [], "rms": [], "channel": "emg_medial"},
        "evidence": [],
    }


def _literal_span(span, raw_text, evidence):
    start, end = span.get("start"), span.get("end")
    item = evidence.get(span.get("evidence_id"), {})
    value = item.get("value")
    return (
        isinstance(start, int) and isinstance(end, int)
        and 0 <= start < end <= len(raw_text)
        and raw_text[start:end] == span.get("text")
        and item.get("modality") == "text"
        and isinstance(value, dict) and value.get("span") == span
    )


def build_event_package(case, analysis):
    text = case.get("raw_text", "")
    semantics = analysis["semantics"]
    evidence = {item["id"]: item for item in analysis["evidence"]}
    fields = {}
    for name, (source, context) in TEXT_FIELDS.items():
        spans = [
            span for span in (semantics.get("spans") or [])
            if span.get("field") == source and _literal_span(span, text, evidence)
        ]
        fields[name] = {
            "value": semantics.get(source),
            "evidence_ids": [span["evidence_id"] for span in spans],
            "spans": spans,
            "context": list(context),
        }
    boundary, physiology = analysis["boundary"], analysis["physiology"]
    window = evidence.get("EMG_WINDOW", {})
    observed_window = window.get("value")
    if (window.get("modality") == "physiology" and isinstance(observed_window, dict)
            and all(observed_window.get(key) == boundary.get(key) for key in ("start", "end"))):
        fields["activity"]["evidence_ids"].append("EMG_WINDOW")
        if fields["trigger_phase"]["spans"]:
            fields["trigger_phase"]["evidence_ids"].append("EMG_WINDOW")
    severity_item = evidence.get("EMG_SEVERITY", {})
    recorded = severity_item.get("value")
    severity_evidence = (severity_item.get("modality") == "physiology" and isinstance(recorded, dict)
                         and all(recorded.get(key) == physiology.get(key) for key in ("severity", "level", "confidence")))
    fields["severity"] = {
        "value": physiology.get("severity"),
        "confidence": physiology.get("confidence"),
        "evidence_ids": ["EMG_SEVERITY"] if severity_evidence else [],
        "context": [],
    }
    package = {
        "boundary": analysis["boundary"], "physiology": physiology, "facial": analysis["facial"],
        "raw_text": text, "fields": fields,
        "reported_side": semantics.get("reported_side"),
        "context": {name: case.get(name) for name in ("task", "configuration", "side")},
        "reliability": analysis["reliability"],
    }
    face = analysis["facial"]
    if face.get("available"):
        observation = evidence.get("FACE_PSPI", {})
        recorded = observation.get("value")
        keys = ("available", "pspi", "level", "quality", "time")
        if (observation.get("modality") != "facial" or not isinstance(recorded, dict)
                or any(face.get(key) != recorded.get(key) for key in keys)):
            package["binding_issues"] = ["The selected facial observation lacks matching recorded evidence."]
    if len(evidence) != len(analysis["evidence"]):
        package.setdefault("binding_issues", []).append("Evidence identifiers must be unique within an event.")
    return package


def event_binding_issues(case, package):
    """Validate the measured window and its observations independently of design eligibility."""
    issues = list(package.get("binding_issues", []))
    boundary = package["boundary"]
    start, end = boundary.get("start"), boundary.get("end")
    if (boundary.get("status", "localized") != "localized"
            or boundary.get("method") == "RMS: no sustained baseline contrast; coarse anchor retained for review"):
        issues.append("The recorded boundary is not a measured event interval.")
    if not all(type(t) in (float, int) and isfinite(t) for t in (start, end)) or not 0 <= start < end:
        issues.append("A finite localized event interval is required.")
    elif isinstance(case.get("duration_s"), (int, float)) and end > case["duration_s"]:
        issues.append("The event interval exceeds the task duration.")

    fields = package["fields"]
    if "EMG_WINDOW" not in fields["activity"]["evidence_ids"]:
        issues.append("The event interval lacks matching measured sEMG window evidence.")
    severity = fields["severity"]
    confidence = severity["confidence"]
    level = package["physiology"].get("level")
    if (not severity["evidence_ids"] or type(level) is not int or not 0 <= level <= 3
            or severity["value"] != LABELS[level] or type(confidence) not in (float, int)
            or not 0 <= confidence <= 1):
        issues.append("A measured sEMG class and confidence must be linked to this event.")
    reliability = package["reliability"]
    face = package["facial"]
    if face.get("available"):
        time, quality, score = (face.get(key) for key in ("time", "quality", "pspi"))
        if (not all(type(v) in (int, float) and isfinite(v) for v in (start, end, time, quality, score))
                or not start <= time < end or not 0.8 <= quality <= 1 or not 0 <= score <= 16
                or type(face.get("level")) is not int or not 0 <= face["level"] <= 3):
            issues.append("The facial observation must be qualified and lie inside the event interval.")
    if (type(level) is int and (not face.get("available") or type(face.get("level")) is int)
            and reliability.get("consistency") != modality_consistency(package["physiology"], face)):
        issues.append("The recorded cross-modal consistency does not match the observed levels.")
    return issues


def grounding_issues(case, package, *, legacy_policy=False):
    """Determine whether this event supports the scoped engineering rules."""
    issues = event_binding_issues(case, package)
    for name, expected in expected_event_semantics(case.get("task"), legacy_policy).items():
        field = package["fields"][name if name != "factor" else "contributing_factor"]
        if expected is None or field["value"] != expected or not field["spans"]:
            issues.append(f"Missing or unsupported evidence binding: {name}.")
    level = package["physiology"].get("level")
    confidence = package["fields"]["severity"]["confidence"]
    reliability = package["reliability"]
    threshold = (reliability.get("physiology_confidence_threshold", PHYSIOLOGY_CONFIDENCE_THRESHOLD)
                 if not legacy_policy else PHYSIOLOGY_CONFIDENCE_THRESHOLD)
    if (type(level) is not int or level == 0 or type(confidence) not in (float, int)
            or type(threshold) not in (float, int) or not 0 <= threshold <= 1
            or not threshold <= confidence <= 1):
        issues.append("An evidence-linked positive sEMG severity is required.")
    if package["reported_side"] is not None and package["reported_side"] != case.get("side"):
        issues.append("The reported knee side conflicts with the declared wearing side.")
    if reliability.get("consistency") == "conflict":
        issues.append("Cross-modal conflict requires a review of the sEMG severity evidence.")
    elif reliability.get("paper_risk"):
        issues.append("Low-confidence severity requires additional evidence before validation.")

    return issues + _context_issues(case, package, check_individual_limits=not legacy_policy)


def _context_issues(case, package, *, check_individual_limits):
    issues = []
    for name, value in package["context"].items():
        if not isinstance(value, str) or not value.strip():
            issues.append(f"Missing or invalid task–configuration context: {name}.")
    if case.get("side") not in ("left", "right"):
        issues.append("Contact region requires an explicitly supported side.")
    if case.get("task") != package["fields"]["activity"]["value"]:
        issues.append("Textual activity conflicts with the recorded task.")
    if case.get("configuration") != "C2":
        issues.append("The synthetic engineering rules cover configuration C2.")
    participant, product = case.get("participant"), case.get("product")
    if not isinstance(participant, dict) or type(participant.get("prior_migration")) is not bool:
        issues.append("Missing required context fact: participant.prior_migration.")
    elif check_individual_limits:
        issues.extend(participant_design_issues(participant))
    if not isinstance(product, dict) or type(product.get("liner_adjustable")) is not bool:
        issues.append("Missing required context fact: product.liner_adjustable.")
        return issues
    models = (case.get("product_model"), product.get("model"), product.get("product_model"))
    if any(model is not None and model != "LLKJ-A" for model in models):
        issues.append("The synthetic engineering rules cover the declared LLKJ-A brace.")
    installed = product.get("installed_modules")
    if installed is not None and (
        not isinstance(installed, list)
        or any(module not in ("strap", "cushion", "liner", "hinge") for module in installed)
    ):
        issues.append("Product installed_modules must contain known module names.")
    return issues
