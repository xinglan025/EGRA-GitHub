"""Same-origin offline demo server and safe, self-contained run exports."""
import base64
from contextlib import asynccontextmanager
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from .storage import Storage
from .workflow import Workflow


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CASE_PATTERN = r"^[A-Z0-9][A-Z0-9_-]{0,63}$"
MAX_REPORT_IMAGE_BYTES = 5_000_000


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: Annotated[StrictStr, Field(pattern=CASE_PATTERN)]


class ConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["confirm", "reject"]
    notes: Annotated[StrictStr, Field(max_length=2000)] = ""


def dataset_path(root: Path, relative: str):
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError("Dataset file path must be a nonempty string")
    candidate = Path(relative)
    if candidate.is_absolute():
        raise ValueError("Dataset file paths must be relative")
    resolved = (root / candidate).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("Dataset file path escapes the dedicated root")
    return resolved


def read_manifest(root: Path):
    cases = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(cases, list):
        raise ValueError("Dataset manifest must be a list of cases")
    seen = set()
    for index, case in enumerate(cases, start=1):
        if not isinstance(case, dict):
            raise ValueError(f"Dataset manifest entry {index} must be an object")
        case_id = case.get("case_id", "")
        if not isinstance(case_id, str) or not re.fullmatch(CASE_PATTERN, case_id) or case_id in seen:
            raise ValueError("Invalid or duplicate case identifier in dataset manifest")
        seen.add(case_id)
        if case.get("source_kind") != "synthetic":
            raise ValueError("Offline demonstration cases must be labeled synthetic")
        for key in ["signal_path", "face_au_path", "frame_path", "video_path"]:
            if case.get(key) is not None:
                dataset_path(root, case[key])
    return cases


def read_report_png(root: Path, relative: str | None) -> bytes | None:
    if not relative:
        return None
    try:
        path = dataset_path(root, relative)
        if path.suffix.lower() != ".png":
            return None
        with path.open("rb") as file:
            contents = file.read(MAX_REPORT_IMAGE_BYTES + 1)
    except (OSError, ValueError):
        return None
    if len(contents) <= MAX_REPORT_IMAGE_BYTES and contents.startswith(b"\x89PNG\r\n\x1a\n"):
        return contents
    return None


def run_report(run: dict, data_root: Path):
    """Escape all recorded values; embed the evidence image and signal without external assets."""
    def text(value):
        return escape(str(value), quote=True)
    def table(columns, rows):
        header = "".join(f"<th>{text(column)}</th>" for column in columns)
        body = "".join("<tr>" + "".join(f"<td>{text(value)}</td>" for value in row) + "</tr>" for row in rows)
        return f"<table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table>"
    frame = ""
    frame_relative = run["case"].get("frame_path")
    facial = run["analysis"].get("facial", {})
    if frame_relative and facial.get("frame_url") == f"/datasets/{frame_relative}":
        expected_digest = run["case"].get("report_frame_sha256")
        contents = read_report_png(data_root, frame_relative) if expected_digest else None
        if contents is not None and sha256(contents).hexdigest() == expected_digest:
            image = base64.b64encode(contents).decode("ascii")
            frame = f'<figure><img alt="Synthetic schematic evidence frame" src="data:image/png;base64,{image}"><figcaption>SYNTHETIC schematic; no participant photograph.</figcaption></figure>'
        else:
            frame = "<p>Schematic unavailable or unverified for this archived run.</p>"
    elif frame_relative:
        frame = "<p>No schematic still is aligned with the selected facial observation for this run.</p>"
    chart = run["analysis"].get("chart", {})
    times, rms = chart.get("times", []), chart.get("rms", [])
    signal_svg = ""
    if times and rms and len(times) == len(rms):
        start, end = min(times), max(times)
        peak = max(rms) or 1
        points = " ".join(f"{40 + (t - start) / max(end - start, 1) * 800:.2f},{190 - y / peak * 160:.2f}" for t, y in zip(times, rms))
        signal_svg = '<svg role="img" aria-label="Measured RMS signal" viewBox="0 0 880 220"><path d="M40 20V190H850" stroke="#789" fill="none"/>' + f'<polyline points="{points}" fill="none" stroke="#177e83" stroke-width="2"/></svg>'
    requirements = table(["Target", "Module", "Parameter", "Direction", "Reason", "Evidence", "Origin", "Status"],
                         [[r.get(key, "") for key in ["target", "module", "parameter", "direction", "reason", "evidence_ids", "origin", "status"]]
                          for r in run["requirements"]])
    constraints = table(["Rule / constraint", "Kind", "Expression", "Satisfied"],
                        [[c["label"], c["kind"], c.get("expression", ""), c["satisfied"]] for c in run["constraints"]])
    stages = table(["Stage", "Status", "Measured ms", "Message"],
                   [[s["label"], s["status"], s["elapsed_ms"], s["message"]] for s in run["stages"]])
    decision_steps = run.get("validation_steps", [])
    decisions = table(["Draft version", "Validation", "Reason", "Next action"],
                      [[step["draft_version"], step["status"], step["reason"], step["next_action"]]
                       for step in decision_steps]) if decision_steps else ""
    handoff = run.get("handoff")
    handoff_note = (f"<p>Expert handoff · {text(handoff['reason_code'])}</p>" if handoff else "")
    record = escape(json.dumps(run, ensure_ascii=False, indent=2, allow_nan=False), quote=True)
    review = "Manual review required; see evidence and validation trace." if run.get("review_required") else "No additional evidence risk flag"
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>EGRA synthetic report {text(run['case_id'])}</title><style>
body{{font:15px/1.6 system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 20px;color:#243744;background:#f5f7f8}}
h1,h2{{color:#176e77}}.notice{{padding:16px;background:#fff0df;border:1px solid #c99b69}}table{{width:100%;border-collapse:collapse;background:white;margin:15px 0}}
th,td{{border:1px solid #d3dee4;padding:8px;text-align:left;overflow-wrap:anywhere}}th{{background:#e4eff1}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#fff;padding:18px;border:1px solid #d3dee4}}
img{{max-width:100%;max-height:350px}}svg{{width:100%;background:white}}@media print{{body{{background:white;margin:0}}}}
</style><h1>EGRA 合成演示分析报告</h1><p class="notice">SYNTHETIC / 合成演示数据。Offline rules, synthetic reference calibration, real Z3 validation. Finite directions are demonstration decisions; CAD is a presentation asset. No trained neural model, physical redesign, clinical validity or measured performance claim.</p>
<p>Case: {text(run['case_id'])} · Status: <strong>{text(run['status'])}</strong><br>Run: {text(run['run_id'])}<br>Created: {text(run['created_at'])}<br>Review: {text(review)}</p>
<h2>Evidence</h2><p>{text(run['case'].get('raw_text', ''))}</p>{signal_svg}{frame}
<h2>Requirements</h2>{requirements}<h2>Solver and explicit domain rules</h2><p>{text(run['solver'].get('message', 'Required evidence needs recovery'))}</p>{constraints}
<h2>Measured workflow stages</h2>{stages}{decisions}{handoff_note}<h2>Complete persisted record</h2><pre>{record}</pre></html>'''


def create_app(data_root: Path | None = None, db_path: Path | None = None):
    root = Path(data_root or os.environ.get("EGRA_DATA_ROOT", PROJECT_ROOT / "datasets")).resolve()
    database = Path(db_path or os.environ.get("EGRA_DB_PATH", PROJECT_ROOT / "runtime" / "egra.sqlite3")).resolve()
    root.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(application):
        if not (root / "manifest.json").is_file():
            from .generate import generate_dataset
            generate_dataset(root)
        application.state.cases = read_manifest(root)
        application.state.storage = Storage(database)
        application.state.workflow = Workflow(root, application.state.storage)
        yield

    application = FastAPI(title="EGRA offline synthetic demonstration", version="1.0.0", lifespan=lifespan)

    def get_run(run_id: UUID):
        record = application.state.storage.get_run(str(run_id))
        if record is None:
            raise HTTPException(404, "Unknown run identifier")
        return record

    @application.get("/api/health")
    def health():
        return {"status": "ok", "application": "egra-demo", "version": "1.0.0"}

    @application.get("/api/cases")
    def cases():
        return {"cases": application.state.cases}

    @application.post("/api/runs")
    def create_run(request: RunRequest):
        case = next((c for c in application.state.cases if c["case_id"] == request.case_id), None)
        if case is None:
            raise HTTPException(404, "Unknown case identifier")
        contents = read_report_png(root, case.get("frame_path"))
        report_digest = sha256(contents).hexdigest() if contents is not None else None
        return application.state.workflow.run({**case, "report_frame_sha256": report_digest})

    @application.get("/api/runs")
    def history():
        return {"runs": application.state.storage.list_runs()}

    @application.get("/api/runs/{run_id}")
    def load_run(run_id: UUID):
        return get_run(run_id)

    @application.get("/api/runs/{run_id}/events")
    def events(run_id: UUID):
        return {"events": get_run(run_id)["stages"]}

    @application.post("/api/runs/{run_id}/confirm")
    def confirm(run_id: UUID, request: ConfirmationRequest):
        try:
            return application.state.storage.confirm(str(run_id), request.decision, request.notes)
        except KeyError:
            raise HTTPException(404, "Unknown run identifier") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @application.get("/api/runs/{run_id}/export")
    def export_json(run_id: UUID):
        record = get_run(run_id)
        contents = json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        return Response(contents, media_type="application/json", headers={
            "Content-Disposition": f'attachment; filename="egra-{run_id}.json"', "X-Content-Type-Options": "nosniff"})

    @application.get("/api/runs/{run_id}/report")
    def export_report(run_id: UUID):
        return HTMLResponse(run_report(get_run(run_id), root), headers={
            "Content-Disposition": f'attachment; filename="egra-{run_id}.html"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})

    application.mount("/datasets", StaticFiles(directory=root), name="datasets")
    frontend = PROJECT_ROOT / "frontend"
    if frontend.is_dir():
        application.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return application


app = create_app()
