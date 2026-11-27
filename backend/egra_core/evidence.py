"""Bind event fields to aligned observations and their current task context."""
from math import isfinite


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
    "activity": "stair descent",
    "factor": "strap pressure",
}


def empty_analysis():
    """Finite, serializable analysis for a run whose required inputs failed."""
    return {
        "boundary": {"start": None, "end": None, "method": "unavailable"},
        "physiology": {"severity": None, "level": None, "confidence": 0, "method": "unavailable",
                       "class_probabilities": {}},
        "facial": {"available": False, "pspi": None, "quality": None, "frame_url": None},
        "semantics": dict.fromkeys((*EXPECTED_SEMANTICS, "spans")),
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
    if evidence.get("EMG_WINDOW", {}).get("modality") == "physiology":
        fields["activity"]["evidence_ids"].append("EMG_WINDOW")
        if fields["trigger_phase"]["spans"]:
            fields["trigger_phase"]["evidence_ids"].append("EMG_WINDOW")
    physiology = analysis["physiology"]
    severity_evidence = evidence.get("EMG_SEVERITY", {}).get("modality") == "physiology"
    fields["severity"] = {
        "value": physiology.get("severity"),
        "confidence": physiology.get("confidence"),
        "evidence_ids": ["EMG_SEVERITY"] if severity_evidence else [],
        "context": [],
    }
    return {
        "boundary": analysis["boundary"], "physiology": physiology, "facial": analysis["facial"],
        "raw_text": text, "fields": fields,
        "reported_side": semantics.get("reported_side"),
        "context": {name: case.get(name) for name in ("task", "configuration", "side")},
        "reliability": analysis["reliability"],
    }


def grounding_issues(case, package):
    """Validate current evidence and context before formulating any adjustment."""
    issues = []
    boundary = package["boundary"]
    start, end = boundary.get("start"), boundary.get("end")
    if not all(type(t) in (float, int) and isfinite(t) for t in (start, end)) or not 0 <= start < end:
        issues.append("A finite localized event interval is required.")
    elif isinstance(case.get("duration_s"), (int, float)) and end > case["duration_s"]:
        issues.append("The event interval exceeds the task duration.")

    fields = package["fields"]
    for name, expected in EXPECTED_SEMANTICS.items():
        field = fields[name] if name != "factor" else fields["contributing_factor"]
        if field["value"] != expected or not field["spans"]:
            issues.append(f"Missing or unsupported evidence binding: {name}.")
    severity = fields["severity"]
    confidence = severity["confidence"]
    if (not severity["evidence_ids"] or severity["value"] not in {"mild", "moderate", "severe"}
            or type(confidence) not in (float, int) or not 0 <= confidence <= 1):
        issues.append("An evidence-linked positive sEMG severity is required.")

    reported_side = package["reported_side"]
    if reported_side is not None and reported_side != case.get("side"):
        issues.append("The reported knee side conflicts with the declared wearing side.")

    reliability = package["reliability"]
    if reliability.get("consistency") == "conflict":
        issues.append("Cross-modal conflict requires a review of the sEMG severity evidence.")
    elif reliability.get("paper_risk"):
        issues.append("Low-confidence severity requires additional evidence before validation.")

    return issues + _context_issues(case, package)


def _context_issues(case, package):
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
