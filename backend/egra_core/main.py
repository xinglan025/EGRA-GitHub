"""Same-origin offline demo server and safe, self-contained run exports."""
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from .dataset import CASE_PATTERN, read_manifest
from .agent_provider import get_provider
from .media import capture_digests, media_slots, verified_media
from .report import recorded_stages, run_report
from .requirements import is_confirmable_snapshot
from .storage import Storage
from .workflow import Workflow


PROJECT_ROOT = Path(__file__).resolve().parents[2]


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: Annotated[StrictStr, Field(pattern=CASE_PATTERN)]


class ConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["confirm", "reject"]
    notes: Annotated[StrictStr, Field(max_length=2000)] = ""


def media_response(contents: bytes, slot: str, requested_range: str | None):
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if slot != "video":
        return Response(contents, media_type="image/png", headers=headers)
    headers["Accept-Ranges"] = "bytes"
    # Serve the verified buffer itself so the underlying file cannot change between verification and delivery.
    interval = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", (requested_range or "").strip())
    if interval and any(interval.groups()):
        first, last = interval.groups()
        size = len(contents)
        start = int(first) if first else max(0, size - int(last))
        stop = min(size, int(last) + 1) if first and last else size
        if start >= stop:
            return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
        headers["Content-Range"] = f"bytes {start}-{stop-1}/{size}"
        return Response(contents[start:stop], status_code=206, media_type="video/mp4", headers=headers)
    return Response(contents, media_type="video/mp4", headers=headers)


def create_app(data_root: Path | None = None, db_path: Path | None = None):
    root = Path(data_root or os.environ.get("EGRA_DATA_ROOT", PROJECT_ROOT / "datasets")).resolve()
    database = Path(db_path or os.environ.get("EGRA_DB_PATH", PROJECT_ROOT / "runtime" / "egra.sqlite3")).resolve()

    @asynccontextmanager
    async def lifespan(application):
        if not (root / "manifest.json").is_file():
            from .generate import generate_dataset
            generate_dataset(root)
        application.state.cases = read_manifest(root)
        application.state.storage = Storage(database)
        application.state.workflow = Workflow(root, application.state.storage, provider=get_provider())
        yield

    application = FastAPI(title="EGRA offline synthetic demonstration", version="1.0.0", lifespan=lifespan)

    def get_run(run_id: UUID):
        try:
            record = application.state.storage.get_run(str(run_id))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        if record is None:
            raise HTTPException(404, "Unknown run identifier")
        return record

    @application.get("/api/health")
    def health():
        models = PROJECT_ROOT / "frontend" / "assets" / "models"
        if (models / "knee-brace-cad.glb").is_file():
            distribution = "local-cad"
        elif ((models / "knee-brace-synthetic.glb").is_file()
              or (PROJECT_ROOT / "scripts" / "generate_synthetic_brace.py").is_file()):
            distribution = "public-synthetic"
        else:
            raise HTTPException(503, "The distribution model is unavailable.")
        provider = application.state.workflow.provider
        return {"status": "ok", "application": "egra-demo", "version": "1.0.0", "distribution": distribution,
                "agent_mode": provider.name if provider else "offline", "agent_model": provider.model if provider else None}

    @application.get("/api/cases")
    def cases():
        return {"cases": application.state.cases}

    def reviewed_snapshot(record: dict, response: Response):
        response.headers["X-EGRA-Confirmable"] = str(is_confirmable_snapshot(record)).lower()
        return record

    @application.post("/api/runs")
    def create_run(request: RunRequest, response: Response):
        case = next((c for c in application.state.cases if c["case_id"] == request.case_id), None)
        if case is None:
            raise HTTPException(404, "Unknown case identifier")
        media = capture_digests(root, media_slots(case).values())
        record = application.state.workflow.run({**case, "media_sha256": media,
                                                 "report_frame_sha256": media.get(case.get("frame_path"))})
        return reviewed_snapshot(record, response)

    @application.get("/api/runs")
    def history():
        return {"runs": application.state.storage.list_runs()}

    @application.get("/api/runs/{run_id}")
    def load_run(run_id: UUID, response: Response):
        return reviewed_snapshot(get_run(run_id), response)

    @application.get("/api/runs/{run_id}/media/{slot}")
    def archived_media(run_id: UUID, slot: str, range_header: Annotated[str | None, Header(alias="Range")] = None):
        contents = verified_media(get_run(run_id), root, slot)
        if contents is None:
            raise HTTPException(404, "Recorded media unavailable or unverified.", headers={"Cache-Control": "no-store"})
        return media_response(contents, slot, range_header)

    @application.get("/api/runs/{run_id}/events")
    def events(run_id: UUID):
        return {"events": recorded_stages(get_run(run_id))}

    @application.post("/api/runs/{run_id}/confirm")
    def confirm(run_id: UUID, request: ConfirmationRequest, response: Response):
        try:
            record = application.state.storage.confirm(str(run_id), request.decision, request.notes)
            return reviewed_snapshot(record, response)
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

    # The lifespan creates missing synthetic inputs when this application actually runs.
    application.mount("/datasets", StaticFiles(directory=root, check_dir=False), name="datasets")
    frontend = PROJECT_ROOT / "frontend"
    if frontend.is_dir():
        application.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return application


app = create_app()
