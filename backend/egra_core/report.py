"""Render a self-contained HTML report from a persisted EGRA run."""
import base64
from html import escape
import json
from math import isfinite
from pathlib import Path

from .media import aligned_face, verified_media
from .requirements import snapshot_status


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return escape(str(value), quote=True)


def recorded_stages(run):
    stages = run.get("stages")
    if not isinstance(stages, list):
        return []
    return [stage for stage in stages if isinstance(stage, dict)
            and isinstance(stage.get("name"), str) and stage["name"].strip()]


def _table(records, columns):
    """Render the available fields of current or partial historical rows."""
    if not isinstance(records, list):
        return "<p>No tabular record available.</p>"
    rows = []
    for record in records:
        if isinstance(record, dict):
            cells = "".join(f"<td>{_text(record.get(key, ''))}</td>" for key in columns.values())
            rows.append(f"<tr>{cells}</tr>")
    if not rows:
        return "<p>No tabular record available.</p>"
    headings = "".join(f"<th>{_text(label)}</th>" for label in columns)
    return f"<table><thead><tr>{headings}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def _schematic(run, root):
    if aligned_face(run):
        contents = verified_media(run, root, "face")
        if contents is None:
            return "<p>Schematic unavailable or unverified for this archived run.</p>"
        image = base64.b64encode(contents).decode("ascii")
        return (f'<figure><img alt="Synthetic schematic evidence frame" src="data:image/png;base64,{image}">'
                '<figcaption>Synthetic schematic evidence frame.</figcaption></figure>')
    if _mapping(run.get("case")).get("frame_path"):
        return "<p>No schematic still is aligned with the selected facial observation for this run.</p>"
    return ""


def _signal_svg(chart):
    times, rms = chart.get("times"), chart.get("rms")
    if not isinstance(times, list) or not isinstance(rms, list) or not times or len(times) != len(rms):
        return ""
    try:
        if any(type(v) not in (float, int) or not isfinite(v) for points in (times, rms) for v in points):
            return ""
        start, end = min(times), max(times)
        peak = max(rms) or 1
        points = " ".join(f"{40 + (t - start) / max(end - start, 1) * 800:.2f},{190 - y / peak * 160:.2f}"
                          for t, y in zip(times, rms))
    except OverflowError:
        return ""
    return ('<svg role="img" aria-label="Measured RMS signal" viewBox="0 0 880 220">'
            '<path d="M40 20V190H850" stroke="#789" fill="none"/>'
            f'<polyline points="{points}" fill="none" stroke="#177e83" stroke-width="2"/></svg>')


def _decision(value):
    record = _mapping(value)
    decision = record.get("decision") if isinstance(value, dict) else value
    if not isinstance(decision, str) or not decision.strip():
        return "No decision recorded"
    label = {"confirm": "Confirmed", "confirmed": "Confirmed", "reject": "Rejected", "rejected": "Rejected"}
    fields = [label.get(decision.strip().lower(), decision), record.get("at"), record.get("notes")]
    return " · ".join(str(item) for item in fields if item)


def run_report(run: dict, data_root: Path) -> str:
    case = _mapping(run.get("case"))
    analysis = _mapping(run.get("analysis"))
    reliability = _mapping(analysis.get("reliability"))
    contract = _mapping(run.get("evidence_contract"))
    flags = (run.get("review_required"), reliability.get("risk"))
    if run.get("workflow_version") in (4, 5) or contract.get("schema_version") in (2, 3):
        event_risk = _mapping(contract.get("reliability")).get("risk")
        risk = "Flagged" if event_risk is True else "No additional risk flag" if event_risk is False else "Unassessed"
    elif any(flag is True for flag in flags):
        risk = "Review required"
        reasons = reliability.get("reasons")
        if isinstance(reasons, list):
            risk = " · ".join([risk, *(item for item in reasons if isinstance(item, str) and item)])
    else:
        risk = "No additional risk flag" if any(flag is False for flag in flags) else "Unrecorded"
    review_required = run.get("review_required")
    review = "Review required" if review_required is True else "No additional review flag" if review_required is False else "Unrecorded"
    if review_required is True and isinstance(reliability.get("reasons"), list):
        review = " · ".join([review, *(item for item in reliability["reasons"] if isinstance(item, str) and item)])
    status = snapshot_status(run)

    items = run.get("requirements")
    columns = {
        "Design goal": "design_goal", "Target": "target", "Module": "module", "Parameter": "parameter",
        "Direction": "direction", "Reason": "reason", "Evidence": "evidence_ids", "Uncertainty": "uncertainty",
        "Engineering basis": "origin", "Status": "status",
    }
    if isinstance(items, list) and any(_mapping(item).get("reconciliation_basis") for item in items):
        columns.update({"Change from previous draft": "change", "Supporting constraints": "constraint_ids"})
        rows = []
        for item in items:
            if isinstance(item, dict):
                basis = _mapping(item.get("reconciliation_basis"))
                rows.append({**item, "change": basis.get("change", ""), "constraint_ids": basis.get("constraint_ids", "")})
        items = rows
    requirements = _table(items, columns)
    if status == "UNVERIFIED":
        requirements = "<p>No verified adjustment. The complete persisted record is included below.</p>"
    constraints = _table(run.get("constraints"), {
        "Rule / constraint": "label", "Kind": "kind", "Expression": "expression", "Satisfied": "satisfied",
    })
    stages = _table(recorded_stages(run), {
        "Stage": "label", "Status": "status", "Measured ms": "elapsed_ms", "Message": "message",
    })
    decisions = _table(run.get("validation_steps"), {
        "Draft version": "draft_version", "Validation": "status", "Reason": "reason", "Next action": "next_action",
    }) if run.get("validation_steps") else ""
    handoff_code = _mapping(run.get("handoff")).get("reason_code")
    handoff = f"<p>Expert handoff · {_text(handoff_code)}</p>" if handoff_code else ""
    solver_message = _mapping(run.get("solver")).get("message", "No solver message recorded.")
    record = _text(json.dumps(run, ensure_ascii=False, indent=2))
    case_id = _text(run.get("case_id", "Unrecorded"))
    execution = _mapping(run.get("execution"))
    engine = execution.get("model") or execution.get("provider") or "Unrecorded"
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>EGRA synthetic report {case_id}</title><style>
body{{font:15px/1.6 system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 20px;color:#243744;background:#f5f7f8}}
h1,h2{{color:#176e77}}.notice{{padding:16px;background:#fff0df;border:1px solid #c99b69}}table{{width:100%;border-collapse:collapse;background:white;margin:15px 0}}
th,td{{border:1px solid #d3dee4;padding:8px;text-align:left;overflow-wrap:anywhere}}th{{background:#e4eff1}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#fff;padding:18px;border:1px solid #d3dee4}}
dt{{font-weight:600}}dd{{margin:0 0 .4em}}img{{max-width:100%;max-height:350px}}svg{{width:100%;background:white}}@media print{{body{{background:white;margin:0}}}}
</style><h1>EGRA 合成演示分析报告</h1><p class="notice">SYNTHETIC / 合成演示数据。This demonstration uses synthetic reference calibration and finite-domain Z3 checks. The 3D asset illustrates design directions. Clinical outcomes and physical performance require independent evaluation.</p>
<p>Case: {case_id} · Status: <strong>{_text(status)}</strong><br>Run: {_text(run.get('run_id', 'Unrecorded'))}<br>Created: {_text(run.get('created_at', 'Unrecorded'))}</p>
<dl><dt>Human decision</dt><dd>{_text(_decision(run.get('confirmation')))}</dd><dt>Evidence risk</dt><dd>{_text(risk)}</dd>
<dt>Run review</dt><dd>{_text(review)}</dd><dt>Requirement analysis</dt><dd>{_text(engine)} · model calls: {_text(execution.get('llm_calls', 'Unrecorded'))}</dd></dl>
<h2>Evidence</h2><p>{_text(case.get('raw_text', ''))}</p>{_signal_svg(_mapping(analysis.get('chart')))}{_schematic(run, data_root)}
<h2>Requirements</h2>{requirements}<h2>Solver and explicit domain rules</h2><p>{_text(solver_message)}</p>{constraints}
<h2>Measured workflow stages</h2>{stages}{decisions}{handoff}<h2>Complete persisted record</h2><pre>{record}</pre></html>'''
