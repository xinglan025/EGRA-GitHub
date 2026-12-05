"""Project a grounded event into a self-contained, versioned agent input."""
from copy import deepcopy
from functools import lru_cache
from importlib.resources import files
import json

from jsonschema import Draft202012Validator, ValidationError

from .evidence import (LABELS, PHYSIOLOGY_CONFIDENCE_THRESHOLD, TEXT_FIELDS, build_event_package,
                       event_binding_issues, event_risk, grounding_issues, modality_consistency, pspi_level)
from .media import aligned_face_observation


CORE_FIELDS = ("location", "sensation", "severity", "trigger_phase", "contributing_factor")
CONTEXT_BINDINGS = {"trigger_phase": ["context.task", "boundary"], "contributing_factor": ["context.configuration"]}


class EvidenceContractError(ValueError):
    """The supplied event, its sources or its evidence bindings are invalid."""


@lru_cache(maxsize=1)
def _validator():
    resource = files(__package__).joinpath("agent_assets", "event.schema.json")
    schema = json.loads(resource.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _pick(record, *keys):
    return {key: record[key] for key in keys if key in record}


def _check_text_field(name, field, observations, *, combine_sides=False):
    if field["value"] is None:
        return
    source = "reported_side" if name == "reported_side" else TEXT_FIELDS[name][0]
    values = set()
    for identifier in field["evidence_ids"]:
        if name in ("activity", "trigger_phase") and identifier == "EMG_WINDOW":
            continue
        item = observations.get(identifier)
        if not item or item.get("field") != source:
            raise EvidenceContractError(f"{name}.evidence_ids: {identifier} does not bind the stated text field")
        values.add(item.get("normalized"))
    if not values:
        raise EvidenceContractError(f"{name}.evidence_ids: a known text value requires a literal source")
    if combine_sides and field["value"] == "ambiguous":
        if values <= {"left", "right", "ambiguous"} and ("ambiguous" in values or values == {"left", "right"}):
            return
        raise EvidenceContractError("reported_side: ambiguity requires bilateral or conflicting source spans")
    if values - {None, field["value"]}:
        raise EvidenceContractError(f"{name}.evidence_ids: linked text disagrees with the normalized value")


def validate_evidence_contract(contract):
    """Validate Draft 2020-12 structure, then resolve references to the supplied data."""
    try:
        json.dumps(contract, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise EvidenceContractError(f"event: expected finite JSON values ({exc})") from exc
    try:
        _validator().validate(contract)
    except ValidationError as exc:
        raise EvidenceContractError(f"{exc.json_path}: {exc.message}") from exc

    observations = contract["observations"]
    raw_text = contract["raw_text"]
    for identifier, item in observations.items():
        if item is None or item["modality"] != "text":
            continue
        start, end = item["start"], item["end"]
        if not 0 <= start < end <= len(raw_text) or raw_text[start:end] != item["quote"]:
            raise EvidenceContractError(f"observations.{identifier}: offsets do not select the quoted raw text")

    boundary, window = contract["boundary"], observations["EMG_WINDOW"]
    start, end = boundary["start_s"], boundary["end_s"]
    if not start < end or (start, end) != (window["start_s"], window["end_s"]):
        raise EvidenceContractError("boundary: interval must equal the measured EMG_WINDOW")
    for name in ("location", "sensation", "trigger_phase", "contributing_factor"):
        _check_text_field(name, contract["fields"][name], observations)
    context = contract["context"]
    for name in ("activity", "reported_side"):
        _check_text_field(name, context[name], observations,
                          combine_sides=name == "reported_side" and contract["schema_version"] >= 3)
    if contract["schema_version"] == 1 and (
            context["activity"]["value"] != context["task"] or context["reported_side"]["value"] not in (None, context["side"])):
        raise EvidenceContractError("context: reported activity or side conflicts with the declared task context")

    measured = observations["EMG_SEVERITY"]
    severity = contract["fields"]["severity"]
    if (severity["evidence_ids"] != ["EMG_SEVERITY"] or severity["value"] != measured["severity"]
            or measured["severity"] != LABELS[measured["level"]]):
        raise EvidenceContractError("fields.severity: label must match the linked EMG_SEVERITY observation")
    face = observations["FACE_PSPI"]
    if face and face["available"] and not start <= face["time_s"] < end:
        raise EvidenceContractError("observations.FACE_PSPI.time_s: sample lies outside the event interval")
    if contract["reliability"]["consistency"] != modality_consistency(measured, face or {}):
        raise EvidenceContractError("reliability.consistency: value disagrees with the recorded modality levels")
    if contract["schema_version"] == 1:
        if not (face and face["available"]) and not contract["reliability"]["risk"]:
            raise EvidenceContractError("reliability.risk: an unavailable facial observation requires review")
        return
    for name, links in CONTEXT_BINDINGS.items():
        field = contract["fields"][name]
        if field["context_refs"] != (links if field["value"] is not None else []):
            raise EvidenceContractError(f"fields.{name}.context_refs: incorrect binding for this field")
    phase = contract["fields"]["trigger_phase"]
    if phase["value"] is not None and "EMG_WINDOW" not in phase["evidence_ids"]:
        raise EvidenceContractError("fields.trigger_phase: a known phase requires the aligned event window")
    if face and face["representative_frame"] is not None:
        tolerance = 1e-6 if contract["schema_version"] >= 3 else 0
        if not face["available"] or abs(face["representative_frame"]["time_s"] - face["time_s"]) > tolerance:
            raise EvidenceContractError("observations.FACE_PSPI: the still must match the chosen AU sample")
    if face and face["available"] and face["level"] != pspi_level(face["pspi"]):
        raise EvidenceContractError("observations.FACE_PSPI: the level disagrees with the recorded PSPI band")
    reliability = contract["reliability"]
    if contract["schema_version"] >= 3 and reliability["facial_quality"] != (face or {}).get("quality"):
        raise EvidenceContractError("reliability.facial_quality: must match the selected facial observation")
    risk = event_risk(measured["confidence"], reliability["consistency"], reliability["physiology_confidence_threshold"])
    if risk != reliability["risk"] or risk != reliability["paper_risk"]:
        raise EvidenceContractError("reliability.risk: inconsistent with the recorded confidence threshold and agreement")
    if _needs_review(contract) and not reliability["review_required"]:
        raise EvidenceContractError("reliability.review_required: the unresolved observations require review")


def _needs_review(contract):
    context, fields = contract["context"], contract["fields"]
    face = contract["observations"]["FACE_PSPI"]
    return (contract["reliability"]["risk"] or not (face and face["available"])
            or fields["severity"]["value"] == "none"
            or any(fields[name]["value"] is None for name in ("location", "sensation", "contributing_factor"))
            or context["activity"]["value"] != context["task"]
            or context["reported_side"]["value"] not in (None, context["side"]))


def _project_observations(case, analysis, fields, context, schema_version):
    source = {item["id"]: item for item in analysis["evidence"]}
    window, severity = source["EMG_WINDOW"]["value"], source["EMG_SEVERITY"]["value"]
    observations = {
        "EMG_WINDOW": {"modality": "physiology", "start_s": window["start"], "end_s": window["end"],
                       **_pick(window, "method")},
        "EMG_SEVERITY": {"modality": "physiology",
                         **_pick(severity, "severity", "level", "confidence", "baseline_rms", "active_rms", "log_rms_contrast"),
                         **_pick(analysis["physiology"], "method", "class_probabilities")},
        "FACE_PSPI": None,
    }
    if "FACE_PSPI" in source:
        face = source["FACE_PSPI"]["value"]
        if source["FACE_PSPI"]["modality"] != "facial":
            raise EvidenceContractError("observations.FACE_PSPI: incorrect source modality")
        observations["FACE_PSPI"] = {"modality": "facial", "available": face["available"],
                                     "pspi": face.get("pspi"), "level": face.get("level"), "quality": face.get("quality"),
                                     "time_s": face.get("time"), **_pick(face, "method")}
        if schema_version >= 2:
            if face["available"] != analysis["facial"]["available"]:
                raise EvidenceContractError("observations.FACE_PSPI: conflicting evidence availability")
            frame = None
            frame_path, frame_time = case.get("frame_path"), face.get("frame_time_s")
            if schema_version >= 3:
                if aligned_face_observation(case, face) and aligned_face_observation(case, analysis["facial"]):
                    frame = {"media_slot": "face", "kind": "synthetic_schematic", "time_s": frame_time}
            elif (face["available"] and frame_path and face.get("frame_url") == f"/datasets/{frame_path}"
                  and frame_time is not None and frame_time == face.get("time")):
                frame = {"media_slot": "frame", "kind": "synthetic_schematic", "time_s": frame_time}
            observations["FACE_PSPI"]["representative_frame"] = frame
    for field in (*fields.values(), context["activity"], context["reported_side"]):
        for identifier in field["evidence_ids"]:
            if identifier in observations:
                continue
            item = source[identifier]
            value = item["value"]
            span = value["span"]
            if identifier != span["evidence_id"]:
                raise EvidenceContractError(f"observations.{identifier}: text span names a different source")
            observations[identifier] = {"modality": item["modality"], "field": span["field"], "quote": span["text"],
                                        "start": span["start"], "end": span["end"], **_pick(value, "normalized")}
            if schema_version >= 3 and value.get("normalized") is None:
                observations[identifier].pop("normalized", None)
    return observations


def build_evidence_contract(case, analysis, package, *, schema_version=3):
    """Project a measured event, preserving earlier representations for archive replay."""
    try:
        if type(schema_version) is not int or schema_version not in (1, 2, 3):
            raise EvidenceContractError("Unsupported event schema version")
        if package != build_event_package(case, analysis):
            raise EvidenceContractError("event_package: the recorded package does not match this case and analysis")
        issues = (grounding_issues(case, package, legacy_policy=True) if schema_version == 1
                  else event_binding_issues(case, package))
        if issues:
            raise EvidenceContractError("event_package: " + " ".join(issues))
        fields = {name: _pick(package["fields"][name], "value", "evidence_ids") for name in CORE_FIELDS}
        side_refs = [span["evidence_id"] for span in (analysis["semantics"].get("spans") or [])
                     if span["field"] == "reported_side"]
        context = {**package["context"], "activity": _pick(package["fields"]["activity"], "value", "evidence_ids"),
                   "reported_side": {"value": package["reported_side"], "evidence_ids": side_refs}}
        if schema_version == 2 and context["activity"]["value"] is None:
            context["activity"]["evidence_ids"] = []
        event = {
            "schema_version": schema_version, "case_id": case["case_id"], "source_kind": case["source_kind"],
            "boundary": {"start_s": package["boundary"]["start"], "end_s": package["boundary"]["end"],
                         "evidence_ids": ["EMG_WINDOW"]},
            "fields": fields, "raw_text": package["raw_text"], "context": context,
            "observations": _project_observations(case, analysis, fields, context, schema_version),
            "reliability": _pick(package["reliability"], "consistency", "risk", "reasons",
                                 "paper_risk", "physiology_confidence_threshold"),
        }
        if schema_version >= 3:
            # Keep extracted spans in the observation pool even if normalization yielded unknown.
            for field in (*fields.values(), context["activity"], context["reported_side"]):
                if field["value"] is None:
                    field["evidence_ids"] = []
            face = event["observations"]["FACE_PSPI"]
            event["reliability"]["facial_quality"] = (face or {}).get("quality")
        if schema_version >= 2:
            for name, links in CONTEXT_BINDINGS.items():
                fields[name]["context_refs"] = links if fields[name]["value"] is not None else []
            reliability = event["reliability"]
            threshold = reliability.setdefault("physiology_confidence_threshold", PHYSIOLOGY_CONFIDENCE_THRESHOLD)
            risk = event_risk(event["observations"]["EMG_SEVERITY"]["confidence"], reliability["consistency"], threshold)
            if reliability.get("paper_risk", risk) != risk:
                raise EvidenceContractError("reliability.paper_risk: the recorded risk contradicts Equation 9")
            review = reliability["risk"]
            reliability.update(risk=risk, paper_risk=risk)
            reliability["review_required"] = bool(review or _needs_review(event))
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise EvidenceContractError(f"event_package: incomplete source data ({exc})") from exc
    validate_evidence_contract(event)
    return deepcopy(event)
