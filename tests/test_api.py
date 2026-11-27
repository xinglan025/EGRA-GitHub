"""HTTP integration tests execute generated synthetic signals, real graph and solver."""
import importlib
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


def test_health_identity_cases_and_same_origin_static_files(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "application": "egra-demo", "version": "1.0.0"}
    cases = client.get("/api/cases").json()["cases"]
    assert {c["case_id"] for c in cases} == {"A24", "FACE_MISSING", "LOCKED_LINER"}
    assert client.get("/datasets/A24/frame.png").headers["content-type"] == "image/png"
    assert client.get("/datasets/../runtime/egra.sqlite3").status_code == 404


@pytest.mark.parametrize("case_id, expected", [("A24", "VALID"), ("FACE_MISSING", "VALID"), ("LOCKED_LINER", "UNRESOLVED")])
def test_real_generated_pipeline_roundtrip_and_events(client, case_id, expected):
    response = client.post("/api/runs", json={"case_id": case_id})
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["status"] == expected
    assert run["solver"]["status"] == ("unsat" if expected == "UNRESOLVED" else "sat")
    assert 7 <= run["analysis"]["boundary"]["start"] < run["analysis"]["boundary"]["end"] <= 19
    assert run["analysis"]["physiology"]["level"] >= 1
    assert len(run["analysis"]["chart"]["times"]) <= 1200
    if case_id == "FACE_MISSING":
        assert run["review_required"] is True
        assert run["analysis"]["reliability"]["consistency"] == "undetermined"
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


def test_confirmation_restart_retrieval_and_rejection(generated, tmp_path):
    create_app = factory()
    db_path = tmp_path / "history.sqlite3"
    with TestClient(create_app(generated, db_path)) as client:
        run = client.post("/api/runs", json={"case_id": "A24"}).json()
        confirmation = client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm", "notes": "人工确认合成示例"})
        assert confirmation.status_code == 200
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


def test_archived_report_omits_unverified_schematic(generated, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(generated / "A24", root / "A24")
    case = json.loads((generated / "manifest.json").read_text(encoding="utf-8"))[0]
    (root / "manifest.json").write_text(json.dumps([case]), encoding="utf-8")
    with TestClient(factory()(root, tmp_path / "report.sqlite3")) as client:
        run = client.post("/api/runs", json={"case_id": "A24"}).json()
        report_url = f"/api/runs/{run['run_id']}/report"
        assert "data:image/png;base64," in client.get(report_url).text
        shutil.copyfile(root / "A24" / "movement-03.png", root / case["frame_path"])
        changed = client.get(report_url)
        assert changed.status_code == 200
        assert "data:image/png;base64," not in changed.text
        assert "unverified" in changed.text.lower()

        shutil.copyfile(generated / case["frame_path"], root / case["frame_path"])
        legacy = {**run, "case": case}
        client.app.state.storage.save_run(legacy)
        assert "data:image/png;base64," not in client.get(report_url).text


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
    # Exercise the active frontend adapter and transport without opening a port.
    script_path = Path(__file__).with_name("test_restored_frontend.cjs")
    result = subprocess.run([node, str(script_path)],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
