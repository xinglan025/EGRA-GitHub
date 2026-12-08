"""HTTP integration tests execute generated synthetic signals, real graph and solver."""
import importlib
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import shutil
import subprocess

from fastapi.testclient import TestClient
import numpy as np
import pytest


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    from egra_core.generate import generate_dataset
    root = tmp_path_factory.mktemp("api-signals")
    generate_dataset(root)
    return root


def factory():
    try:
        return importlib.import_module("egra_core.main").create_app
    except ModuleNotFoundError as exc:
        pytest.fail(f"Required API implementation is absent: {exc}")


@pytest.fixture
def client(generated, tmp_path):
    with TestClient(factory()(data_root=generated, db_path=tmp_path / "runs.sqlite3")) as connection:
        yield connection


def test_constructing_app_defers_dataset_writes_until_it_starts(tmp_path):
    data = tmp_path / "generated-on-start"
    app = factory()(data, tmp_path / "runtime.sqlite3")
    assert not data.exists()
    with TestClient(app) as connection:
        assert connection.get("/api/cases").status_code == 200
        assert connection.get("/datasets/manifest.json").status_code == 200
    assert (data / "manifest.json").is_file()


def test_health_identity_cases_and_same_origin_static_files(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    models = Path(__file__).resolve().parents[1] / "frontend" / "assets" / "models"
    expected_distribution = "local-cad" if (models / "knee-brace-cad.glb").is_file() else "public-synthetic"
    assert health.json() == {"status": "ok", "application": "egra-demo", "version": "1.0.0",
                             "distribution": expected_distribution, "agent_mode": "offline", "agent_model": None}
    cases = client.get("/api/cases").json()["cases"]
    assert {c["case_id"] for c in cases} == {"A24", "FACE_MISSING", "LOCKED_LINER"}
    assert client.get("/datasets/A24/frame.png").headers["content-type"] == "image/png"
    assert client.get("/datasets/../runtime/egra.sqlite3").status_code == 404


def test_health_accepts_source_distribution_before_optional_model_generation(client, tmp_path, monkeypatch):
    from egra_core import main

    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    assert client.get("/api/health").status_code == 503
    generator = tmp_path / "scripts/generate_synthetic_brace.py"
    generator.parent.mkdir()
    generator.touch()
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["distribution"] == "public-synthetic"


@pytest.mark.parametrize("case_id, expected", [("A24", "VALID"), ("FACE_MISSING", "VALID"), ("LOCKED_LINER", "UNRESOLVED")])
def test_real_generated_pipeline_roundtrip_and_events(client, case_id, expected):
    response = client.post("/api/runs", json={"case_id": case_id})
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["status"] == expected
    eligibility = str(expected == "VALID").lower()
    assert response.headers.get("X-EGRA-Confirmable") == eligibility
    assert client.get(f"/api/runs/{run['run_id']}").headers["X-EGRA-Confirmable"] == eligibility
    assert run["solver"]["status"] == ("unsat" if expected == "UNRESOLVED" else "sat")
    assert 7 <= run["analysis"]["boundary"]["start"] < run["analysis"]["boundary"]["end"] <= 19
    assert run["analysis"]["physiology"]["level"] >= 1
    assert len(run["analysis"]["chart"]["times"]) <= 1200
    if case_id == "FACE_MISSING":
        assert run["review_required"] is True
        assert run["analysis"]["reliability"]["consistency"] == "undetermined"
        assert run["evidence_contract"]["reliability"]["risk"] is False
        summary = client.get(f"/api/runs/{run['run_id']}/report").text.partition("<pre>")[0]
        assert "Evidence risk</dt><dd>No additional risk flag" in summary
        assert "Run review</dt><dd>Review required" in summary
    assert client.get(f"/api/runs/{run['run_id']}").json() == run
    events = client.get(f"/api/runs/{run['run_id']}/events").json()["events"]
    names = [event["name"] for event in events]
    expected_stages = ["ingest", "localize", "ground", "retrieve", "formulate", "validate", "persist"]
    positions = [names.index(stage) for stage in expected_stages]
    assert positions == sorted(positions)
    assert names[-1] == "persist"
    history = client.get("/api/runs").json()["runs"]
    assert any(summary["run_id"] == run["run_id"] for summary in history)


def test_nonvalid_cannot_be_confirmed_and_requests_are_strict(client):
    run = client.post("/api/runs", json={"case_id": "LOCKED_LINER"}).json()
    assert client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm"}).status_code == 409
    assert client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "approve"}).status_code == 422
    assert client.post("/api/runs", json={"case_id": "UNKNOWN"}).status_code == 404
    assert client.post("/api/runs", json={"case_id": "../A24"}).status_code == 422
    assert client.post("/api/runs", json={"case_id": 24}).status_code == 422
    assert client.post("/api/runs", json={"case_id": "A24", "status": "VALID"}).status_code == 422
    assert client.get("/api/runs/not-a-uuid").status_code == 422
    assert client.get("/api/runs/00000000-0000-4000-8000-000000000000").status_code == 404


def test_one_unreadable_snapshot_does_not_disable_history(client):
    from uuid import uuid4

    good = client.post("/api/runs", json={"case_id": "A24"}).json()
    broken = str(uuid4())
    with client.app.state.storage._connect() as conn:
        conn.execute("INSERT INTO runs VALUES (?, ?, ?, ?, ?)",
                     (broken, "A24", good["created_at"], "VALID", "{"))
    listed = {item["run_id"]: item for item in client.get("/api/runs").json()["runs"]}
    assert listed[good["run_id"]]["status"] == "VALID"
    assert listed[broken]["status"] == "UNVERIFIED"
    assert client.get(f"/api/runs/{broken}").status_code == 409
    assert client.get(f"/api/runs/{good['run_id']}").json() == good


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_nonfinite_archived_sample_is_unreadable_across_all_views(client, number):
    run = client.post("/api/runs", json={"case_id": "A24"}).json()
    endpoint = f"/api/runs/{run['run_id']}"
    assert client.post(endpoint + "/confirm", json={"decision": "confirm"}).status_code == 200
    store = client.app.state.storage
    archived = store.get_run(run["run_id"])
    archived["analysis"]["chart"]["rms"][0] = "old_numeric_sample"
    payload = json.dumps(archived).replace('"old_numeric_sample"', number)
    with store._connect() as conn:
        conn.execute("UPDATE runs SET payload=? WHERE run_id=?", (payload, run["run_id"]))
    for suffix in ("", "/events", "/export", "/report"):
        assert client.get(endpoint + suffix).status_code == 409
    summary, = client.get("/api/runs").json()["runs"]
    assert summary["status"] == "UNVERIFIED" and summary["confirmation"] is None
    assert store.confirmed_memory() == []
    assert client.post(endpoint + "/confirm", json={"decision": "confirm"}).status_code == 409


def test_confirmation_restart_retrieval_and_rejection(generated, tmp_path):
    create_app = factory()
    db_path = tmp_path / "history.sqlite3"
    with TestClient(create_app(generated, db_path)) as client:
        run = client.post("/api/runs", json={"case_id": "A24"}).json()
        confirmation = client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm", "notes": "人工确认合成示例"})
        assert confirmation.status_code == 200
        assert confirmation.headers["X-EGRA-Confirmable"] == "true"
    with TestClient(create_app(generated, db_path)) as client:
        memory, = client.app.state.storage.confirmed_memory()
        assert (memory["task"], memory["side"], memory["configuration"]) == ("stair descent", "left", "C2")
        assert memory["product"]["liner_adjustable"] is True
        assert memory["requirements"] == run["requirements"]
        loaded = client.get(f"/api/runs/{run['run_id']}").json()
        assert loaded["confirmation"]["decision"] == "confirm"
        second = client.post("/api/runs", json={"case_id": "FACE_MISSING"}).json()
        assert any(m.get("run_id") == run["run_id"] for m in second["retrieval"]["matches"])
        assert client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "reject"}).status_code == 200
        assert client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "reject"}).status_code == 200
        third = client.post("/api/runs", json={"case_id": "A24"}).json()
        assert not any(m.get("run_id") == run["run_id"] for m in third["retrieval"]["matches"])


def test_exports_escape_notes_and_are_self_contained(client):
    run = client.post("/api/runs", json={"case_id": "A24"}).json()
    client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm", "notes": '<script>alert("x")</script>&私密'})
    exported = client.get(f"/api/runs/{run['run_id']}/export")
    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    assert exported.json()["confirmation"]["notes"].startswith("<script>")
    report = client.get(f"/api/runs/{run['run_id']}/report")
    assert report.status_code == 200
    assert "attachment" in report.headers["content-disposition"]
    assert "charset=utf-8" in report.headers["content-type"]
    assert "<script>" not in report.text
    assert "&lt;script&gt;" in report.text
    assert "data:image/png;base64," in report.text
    assert '<script src=' not in report.text and '<link ' not in report.text
    assert "SYNTHETIC" in report.text and run["run_id"] in report.text
    summary = report.text.partition("<pre>")[0]
    assert "<strong>VALID</strong>" in summary
    assert "Human decision</dt><dd>Confirmed" in summary
    assert "Evidence risk</dt><dd>No additional risk flag" in summary
    assert "&lt;script&gt;" in summary


@pytest.mark.parametrize("stages", [None, {"validate": "legacy"}, [None, "partial", {"name": "ingest"}]])
def test_incomplete_archived_report_has_neutral_status_and_original_record(client, stages):
    run = client.post("/api/runs", json={"case_id": "A24"}).json()
    old = {key: run[key] for key in ("run_id", "created_at", "case_id", "status")}
    old.update(case=None, analysis={"chart": {"times": ["x"], "rms": [1]}}, stages=stages,
               requirements=["old format"], solver=None, constraints=[None], validation_steps=[42],
               handoff={"reason": "legacy"}, confirmation="rejected")
    store = client.app.state.storage
    with store._connect() as conn:
        conn.execute("UPDATE runs SET payload=? WHERE run_id=?", (json.dumps(old), old["run_id"]))
    response = client.get(f"/api/runs/{run['run_id']}/report")
    assert response.status_code == 200
    summary, _, raw = response.text.partition("<pre>")
    assert "<strong>UNVERIFIED</strong>" in summary
    assert "<strong>VALID</strong>" not in summary
    assert "Human decision</dt><dd>Rejected" in summary
    assert "Evidence risk</dt><dd>Unrecorded" in summary
    assert "data:image/png;base64," not in summary
    assert json.loads(unescape(raw.partition("</pre>")[0])) == old


@pytest.mark.parametrize("stages, expected", [
    ({}, []), ({"stages": None}, []), ({"stages": {"ingest": "old format"}}, []),
    ({"stages": [None, {"label": "partial"}, {"name": "ground", "status": "completed"}]},
     [{"name": "ground", "status": "completed"}]),
])
def test_events_returns_only_recorded_named_stages(client, stages, expected):
    from uuid import uuid4

    run_id = str(uuid4())
    run = {"run_id": run_id, "case_id": "A24", "created_at": "2026-10-01", "status": "RECOVER", **stages}
    client.app.state.storage.save_run(run)
    response = client.get(f"/api/runs/{run_id}/events")
    assert response.status_code == 200
    assert response.json() == {"events": expected}
    assert client.get(f"/api/runs/{run_id}/export").json() == run


def test_unverified_report_keeps_unsubstantiated_adjustments_in_original_record(client):
    run = client.post("/api/runs", json={"case_id": "A24"}).json()
    run["solver"]["status"] = "not_run"
    client.app.state.storage.save_run(run)
    summary, _, raw = client.get(f"/api/runs/{run['run_id']}/report").text.partition("<pre>")
    assert "<strong>UNVERIFIED</strong>" in summary
    assert "<td>validated</td>" not in summary
    assert "No verified adjustment" in summary
    assert json.loads(unescape(raw.partition("</pre>")[0])) == run


def test_archived_report_omits_unverified_schematic(generated, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(generated / "A24", root / "A24")
    case = json.loads((generated / "manifest.json").read_text(encoding="utf-8"))[0]
    (root / "manifest.json").write_text(json.dumps([case]), encoding="utf-8")
    with TestClient(factory()(root, tmp_path / "report.sqlite3")) as client:
        run = client.post("/api/runs", json={"case_id": "A24"}).json()
        report_url = f"/api/runs/{run['run_id']}/report"
        media_url = f"/api/runs/{run['run_id']}/media"
        inputs = [case["signal_path"], case["face_au_path"], "A24/calibration.json"]
        assert run["case"]["input_sha256"] == {
            path: sha256((root / path).read_bytes()).hexdigest() for path in inputs}
        frame_slot = run["evidence_contract"]["observations"]["FACE_PSPI"]["representative_frame"]["media_slot"]
        media_paths = {frame_slot: case["frame_path"], "frame": case["frame_path"], "movement": case["movement_frame_path"],
                       "video": case["video_path"], **{f"movement-{i}": frame["path"]
                           for i, frame in enumerate(case["movement_frames"], 1)}}
        for slot, path in media_paths.items():
            response = client.get(f"{media_url}/{slot}")
            assert response.status_code == 200
            assert response.content == (root / path).read_bytes()
            assert "no-store" in response.headers["cache-control"]
        video = (root / case["video_path"]).read_bytes()
        for request_range, start, end in (("bytes=8-31", 8, 32), ("bytes=-16", len(video)-16, len(video)),
                                          ("bytes=9-", 9, len(video))):
            fragment = client.get(f"{media_url}/video", headers={"Range": request_range})
            assert fragment.status_code == 206
            assert fragment.headers["content-range"] == f"bytes {start}-{end-1}/{len(video)}"
            assert fragment.content == video[start:end]
        assert client.get(f"{media_url}/video", headers={"Range": f"bytes={len(video)}-"}).status_code == 416
        assert "data:image/png;base64," in client.get(report_url).text
        shutil.copyfile(root / "A24" / "movement-03.png", root / case["frame_path"])
        assert client.get(f"{media_url}/face").status_code == 404
        assert client.get(f"{media_url}/frame").status_code == 404
        for slot in ("movement", "video"):
            with (root / media_paths[slot]).open("ab") as file:
                file.write(b"changed")
            assert client.get(f"{media_url}/{slot}").status_code == 404
        assert client.get(f"{media_url}/movement-3").status_code == 404
        changed = client.get(report_url)
        assert changed.status_code == 200
        assert "data:image/png;base64," not in changed.text
        assert "unverified" in changed.text.lower()

        shutil.copyfile(generated / case["frame_path"], root / case["frame_path"])
        legacy = {**run, "case": case}
        client.app.state.storage.save_run(legacy)
        assert "data:image/png;base64," not in client.get(report_url).text
        for slot in media_paths:
            assert client.get(f"{media_url}/{slot}").status_code == 404
        legacy["case"] = {**case, "report_frame_sha256": run["case"]["report_frame_sha256"]}
        client.app.state.storage.save_run(legacy)
        assert client.get(f"{media_url}/face").status_code == 200
        legacy["analysis"]["facial"]["time"] += 0.5
        client.app.state.storage.save_run(legacy)
        assert client.get(f"{media_url}/face").status_code == 404
        assert "data:image/png;base64," not in client.get(report_url).text
        legacy["analysis"]["facial"].pop("frame_url")
        client.app.state.storage.save_run(legacy)
        assert client.get(f"{media_url}/face").status_code == 404
        assert "data:image/png;base64," not in client.get(report_url).text


@pytest.fixture
def changing_inputs(generated, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(generated / "A24", root / "A24")
    case = json.loads((generated / "manifest.json").read_text(encoding="utf-8"))[0]
    (root / "manifest.json").write_text(json.dumps([case]), encoding="utf-8")
    with TestClient(factory()(root, tmp_path / "inputs.sqlite3")) as client:
        yield client, root, case


def test_input_digest_uses_the_signal_actually_parsed(changing_inputs, monkeypatch):
    client, root, case = changing_inputs
    flow = client.app.state.workflow
    sense = flow.sense
    signal = root / case["signal_path"]
    before = sha256(signal.read_bytes()).hexdigest()

    def replace_then_sense(entry, data_root):
        rows = signal.read_bytes().splitlines(keepends=True)
        time_value, _, lateral = rows[1].split(b",")
        rows[1] = b",".join((time_value, b"0.1234567", lateral))
        signal.write_bytes(b"".join(rows))
        return sense(entry, data_root)

    monkeypatch.setattr(flow, "sense", replace_then_sense)
    run = client.post("/api/runs", json={"case_id": "A24"}).json()
    stored = client.get(f"/api/runs/{run['run_id']}").json()
    assert stored["analysis"]["chart"]["raw"][0] == 0.1234567
    digest = stored["case"]["input_sha256"][case["signal_path"]]
    assert digest == sha256(signal.read_bytes()).hexdigest() and digest != before
    assert "input_sha256" not in client.get("/api/cases").json()["cases"][0]


def test_partial_and_retried_sensing_preserve_which_versions_were_read(changing_inputs, monkeypatch):
    client, root, case = changing_inputs
    calibration = root / "A24/calibration.json"
    signal = root / case["signal_path"]
    first = sha256(signal.read_bytes()).hexdigest()
    read_bytes = Path.read_bytes
    attempts = 0

    def interrupt_once(path):
        nonlocal attempts
        if path == calibration and attempts == 0:
            attempts += 1
            signal.write_bytes(read_bytes(signal) + b"\n")
            raise InterruptedError("retry reading calibration")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", interrupt_once)
    run = client.post("/api/runs", json={"case_id": "A24"}).json()
    assert run["status"] == "VALID" and len(run["recovery_attempts"]) == 1
    assert run["recovery_attempts"][0]["input_sha256"] == {case["signal_path"]: first}
    current = sha256(signal.read_bytes()).hexdigest()
    assert current != first and run["case"]["input_sha256"][case["signal_path"]] == current

    calibration.unlink()
    missing = client.post("/api/runs", json={"case_id": "A24"}).json()
    assert missing["status"] == "RECOVER"
    assert missing["case"]["input_sha256"] == {case["signal_path"]: current}


def test_incomplete_case_context_returns_durable_recovery(generated, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(generated / "A24", root / "A24")
    case = json.loads((generated / "manifest.json").read_text(encoding="utf-8"))[0]
    del case["task"]
    (root / "manifest.json").write_text(json.dumps([case]), encoding="utf-8")
    db_path = tmp_path / "context.sqlite3"
    with TestClient(factory()(root, db_path), raise_server_exceptions=False) as client:
        response = client.post("/api/runs", json={"case_id": "A24"})
        assert response.status_code == 200, response.text
        run = response.json()
        assert run["status"] == "RECOVER"
        assert any("task" in reason.lower() for reason in run["recovery_reasons"])
        assert client.get(f"/api/runs/{run['run_id']}").json() == run


def test_create_run_persists_one_complete_snapshot(client, monkeypatch):
    storage = client.app.state.storage
    save_run = storage.save_run
    saved_stages = []

    def record_write(run):
        saved_stages.append([stage["name"] for stage in run["stages"]])
        save_run(run)

    monkeypatch.setattr(storage, "save_run", record_write)
    response = client.post("/api/runs", json={"case_id": "A24"})
    assert response.status_code == 200
    run = response.json()
    assert saved_stages == [[stage["name"] for stage in run["stages"]]]
    assert saved_stages[0][-1] == "persist"
    assert storage.get_run(run["run_id"]) == run


def test_malformed_manifest_entry_fails_at_startup(tmp_path):
    (tmp_path / "manifest.json").write_text("[null]", encoding="utf-8")
    with pytest.raises(ValueError, match="manifest entry 1.*object"):
        with TestClient(factory()(tmp_path, tmp_path / "invalid.sqlite3")):
            pass


def test_unknown_text_recovers_without_false_semantics(generated, tmp_path):
    root = tmp_path / "isolated-data"
    root.mkdir()
    # Use original generated file paths from the same data root but change only evidence text.
    manifest = json.loads((generated / "manifest.json").read_text(encoding="utf-8"))
    broken = next(c for c in manifest if c["case_id"] == "A24")
    broken["raw_text"] = "没有可识别的描述"
    # Absolute input paths are forbidden by app policy, so copy one complete case.
    import shutil
    shutil.copytree(generated / "A24", root / "A24")
    (root / "manifest.json").write_text(json.dumps([broken], ensure_ascii=False), encoding="utf-8")
    with TestClient(factory()(root, tmp_path / "recover.sqlite3")) as client:
        run = client.post("/api/runs", json={"case_id": "A24"}).json()
        assert run["status"] == "RECOVER"
        assert run["requirements"] == []
        assert run["analysis"]["semantics"]["location"] is None
        assert client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm"}).status_code == 409


@pytest.mark.parametrize("damage", ["negated", "truncated"])
def test_invalid_evidence_returns_finite_durable_recovery(generated, tmp_path, damage):
    root = tmp_path / "data"
    shutil.copytree(generated / "A24", root / "A24")
    manifest = json.loads((generated / "manifest.json").read_text(encoding="utf-8"))
    case = next(c for c in manifest if c["case_id"] == "A24")
    if damage == "negated":
        case["raw_text"] = "下楼梯时，左膝内侧接触处没有压迫，绑带并没有勒紧。"
    else:
        path = root / case["signal_path"]
        path.write_text("\n".join(path.read_text(encoding="utf-8").splitlines()[:2001]) + "\n", encoding="utf-8")
    (root / "manifest.json").write_text(json.dumps([case], ensure_ascii=False), encoding="utf-8")
    db_path = tmp_path / "recovery.sqlite3"
    with TestClient(factory()(root, db_path)) as connection:
        response = connection.post("/api/runs", json={"case_id": "A24"})
        assert response.status_code == 200, response.text
        run = response.json()
        assert run["status"] == "RECOVER"
        assert run["requirements"] == []
        assert run["review_required"] is True
        assert run["recovery_reasons"]
        assert run["analysis"]["semantics"]["sensation"] is None
        assert run["analysis"]["semantics"]["factor"] is None
        json.dumps(run, allow_nan=False)
        assert connection.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm"}).status_code == 409
        exported = connection.get(f"/api/runs/{run['run_id']}/export")
        assert exported.status_code == 200 and exported.json() == run
    with TestClient(factory()(root, db_path)) as restarted:
        assert restarted.get(f"/api/runs/{run['run_id']}").json() == run
        assert any(row["run_id"] == run["run_id"] for row in restarted.get("/api/runs").json()["runs"])



@pytest.mark.parametrize(("scenario", "expected"), [
    ("positive", "VALID"),
    ("negative", "NO_DISCOMFORT"),
    ("anchor_missing", "RECOVER"),
    ("side_mismatch", "RECOVER"),
])
def test_grid_replay_from_actual_input_files(generated, tmp_path, scenario, expected):
    root = tmp_path / "grid-data"
    shutil.copytree(generated / "A24", root / "A24")
    case = json.loads((generated / "manifest.json").read_text(encoding="utf-8"))[0]
    case["localization_mode"] = "candidate_grid_rms"
    case["face_au_path"] = None
    if scenario in ("negative", "anchor_missing"):
        signal_path = root / case["signal_path"]
        signal = np.loadtxt(signal_path, delimiter=",", skiprows=1)
        # A low, sustained EMG baseline with nonzero AC amplitude and no local burst.
        signal[:, 1] = 0.04 * np.sin(2 * np.pi * 85 * signal[:, 0])
        np.savetxt(signal_path, signal, delimiter=",", header="time_s,emg_medial,emg_lateral",
                   comments="", fmt=("%.3f", "%.8f", "%.8f"))
        case["raw_text"] = "下楼时没有压迫，膝关节活动正常。"
        if scenario == "anchor_missing":
            case["anchor"] = None
    elif scenario == "side_mismatch":
        case["raw_text"] = "右膝内侧受到压迫，下楼时最明显。绑带过紧。"
    (root / "manifest.json").write_text(json.dumps([case], ensure_ascii=False), encoding="utf-8")
    with TestClient(factory()(root, tmp_path / "grid.sqlite3")) as connection:
        response = connection.post("/api/runs", json={"case_id": "A24"})
        assert response.status_code == 200, response.text
        run = response.json()
        assert run["status"] == expected
        boundary = run["analysis"]["boundary"]
        if scenario == "positive":
            assert boundary["end"] - boundary["start"] == 1
            assert boundary["start"] % 0.5 == 0
            assert [step["status"] for step in run["validation_steps"]] == ["RECONCILE", "VALID"]
        elif scenario == "side_mismatch":
            assert "side" in " ".join(run["handoff"]["reasons"])
        else:
            assert boundary["start"] is None and boundary["end"] is None
            assert run["event_package"] is None
            assert run["requirements"] == []
            assert connection.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm"}).status_code == 409
        assert connection.get(f"/api/runs/{run['run_id']}").json() == run

def test_restored_frontend_adapter_and_transport_regressions():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is unavailable for the frontend behavior check")
    # The redesigned page's fake-DOM harness is superseded. Exercise the actual
    # restored adapter and injected transport without requiring a live HTTP port.
    script_path = Path(__file__).with_name("test_restored_frontend.cjs")
    result = subprocess.run([node, str(script_path)],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
