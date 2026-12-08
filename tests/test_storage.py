"""Recovery memory and run state share a durable SQLite transaction."""
from copy import deepcopy

import pytest

from egra_core.storage import Storage


@pytest.fixture(scope="module")
def snapshot_inputs(tmp_path_factory):
    from egra_core.generate import generate_dataset

    root = tmp_path_factory.mktemp("storage-inputs")
    generate_dataset(root)
    return root


@pytest.fixture(scope="module")
def valid_snapshot(tmp_path_factory, snapshot_inputs):
    from egra_core.dataset import read_manifest
    from egra_core.workflow import Workflow

    storage = Storage(tmp_path_factory.mktemp("snapshots") / "source.sqlite3")
    return Workflow(snapshot_inputs, storage).run(read_manifest(snapshot_inputs)[0])


@pytest.fixture(scope="module")
def recovered_snapshot(tmp_path_factory, snapshot_inputs):
    from egra_core.dataset import read_manifest
    from egra_core.sensing import analyze_case
    from egra_core.workflow import Workflow

    store = Storage(tmp_path_factory.mktemp("retry") / "source.sqlite3")
    attempts = iter(("interrupted", "available"))
    def sense(case, data_root):
        if next(attempts) == "interrupted":
            raise InterruptedError("temporary interruption")
        return analyze_case(case, data_root)
    return Workflow(snapshot_inputs, store, sensing_fn=sense).run(read_manifest(snapshot_inputs)[0])


@pytest.mark.parametrize("alteration", ["forbidden_liner", "missing_prior_preference", "false_sources",
                                        "omitted_sources", "false_rule", "inactive_rule", "optimum_citations"])
def test_archive_review_reconstructs_constraints_from_the_case(tmp_path, valid_snapshot, alteration):
    from copy import deepcopy

    run = deepcopy(valid_snapshot)
    participant = run["case"]["participant"]
    if alteration == "forbidden_liner":
        participant["allowed_directions"] = {"liner_retention": []}
    elif alteration == "missing_prior_preference":
        participant["preferred_directions"] = {"strap_preload": "retain"}
    run["context"]["participant_prior"] = deepcopy(participant)
    traces = [run["solver"]["trace"], run["constraints"], run["validation_steps"][-1]["constraints"],
              run["reconciliation"]["trace"]]
    for trace in traces:
        prior = next(row for row in trace if row["id"] == "E_MIGRATION")
        fixed = next(row for row in trace if row["id"] == "H_FIXED_LINER")
        if alteration == "false_sources": prior["context_refs"] = ["/context/product_boundary/modules/hinge"]
        if alteration == "omitted_sources": prior.pop("context_refs", None)
        if alteration == "false_rule": fixed["expression"] = "True"
        if alteration == "inactive_rule": fixed["active"] = True
    if alteration == "optimum_citations":
        next(row for row in traces[-1] if row["id"] == "E_CONTACT")["evidence_ids"] = []

    store = Storage(tmp_path / "review.sqlite3")
    store.save_run(run)
    assert store.list_runs()[0]["status"] == "UNVERIFIED"
    with pytest.raises(ValueError, match="VALID"):
        store.confirm(run["run_id"], "confirm")
    assert store.confirmed_memory() == []


def test_snapshot_retry_cannot_undo_an_explicit_decision(tmp_path, valid_snapshot):
    storage = Storage(tmp_path / "review.sqlite3")
    run = valid_snapshot
    storage.save_run(run)
    reviewed = storage.confirm(run["run_id"], "confirm", "checked")
    storage.save_run(run)
    assert storage.get_run(run["run_id"]) == reviewed
    assert storage.confirmed_memory()[0]["confirmation"] == reviewed["confirmation"]
    with pytest.raises(ValueError, match="reviewed"):
        storage.save_run({**run, "status": "RECOVER"})
    withdrawn = storage.confirm(run["run_id"], "reject")
    storage.save_run(run)
    assert storage.get_run(run["run_id"]) == withdrawn
    assert not storage.confirmed_memory()


@pytest.mark.parametrize("path,value", [
    (("solver", "status"), "unknown"),
    (("solver", "model", "liner_retention"), 0),
    (("requirements",), []),
    (("requirements", 0, "origin"), "reconciled"),
    (("requirements", 0, "status"), "proposed"),
    (("requirements", 0, "direction"), "increase"),
    (("requirements", 0, "evidence_ids"), ["unrecorded"]),
    (("requirements", 0, "evidence_ids"), ["EMG_SEVERITY"]),
    (("analysis", "evidence"), []),
    (("constraints",), []),
    (("constraints", 0, "satisfied"), False),
    (("case", "product", "liner_adjustable"), False),
    (("context", "product_boundary", "modules", "strap", "installed"), False),
    (("validation_steps", -1, "status"), "RECONCILE"),
    (("drafts",), []),
    (("event_package", "fields", "location", "value"), "elsewhere"),
    (("analysis", "evidence", 0, "value", "end"), 0.01),
])
def test_confirm_requires_intact_validated_snapshot(tmp_path, valid_snapshot, path, value):
    storage = Storage(tmp_path / "verify.sqlite3")
    run = deepcopy(valid_snapshot)
    parent = run
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    storage.save_run(run)
    with pytest.raises(ValueError, match="VALID"):
        storage.confirm(run["run_id"], "confirm")
    assert storage.get_run(run["run_id"])["confirmation"] is None
    assert storage.confirmed_memory() == []


def test_missing_required_constraint_cannot_be_confirmed_even_if_all_others_pass(tmp_path, valid_snapshot):
    store = Storage(tmp_path / "missing.sqlite3")
    run = deepcopy(valid_snapshot)
    for key in (run["constraints"], run["solver"]["trace"]):
        key[:] = [constraint for constraint in key if constraint["id"] != "D5_NO_UNNEEDED_CHANGE"]
    store.save_run(run)
    with pytest.raises(ValueError, match="VALID"):
        store.confirm(run["run_id"], "confirm")


@pytest.mark.parametrize("stale", ["coarse_anchor", "resolved_report"])
def test_confirmation_rechecks_retired_evidence_interpretations(tmp_path, valid_snapshot, stale):
    store = Storage(tmp_path / "retired.sqlite3")
    run = deepcopy(valid_snapshot)
    if stale == "coarse_anchor":
        run["analysis"]["boundary"] = {
            **run["case"]["anchor"],
            "method": "RMS: no sustained baseline contrast; coarse anchor retained for review",
        }
    else:
        # The old extractor retained the earlier literal spans when the person
        # added that the reported symptoms had since resolved.
        run["case"]["raw_text"] += "现在这些症状都已消失。"
    store.save_run(run)
    with pytest.raises(ValueError, match="VALID"):
        store.confirm(run["run_id"], "confirm")


def test_confirmation_api_rejects_status_only_snapshot(tmp_path, valid_snapshot, snapshot_inputs):
    from fastapi.testclient import TestClient
    from egra_core.main import create_app

    with TestClient(create_app(snapshot_inputs, tmp_path / "incomplete.sqlite3")) as client:
        store = client.app.state.storage
        run = {key: valid_snapshot[key] for key in ("case_id", "run_id", "created_at", "status")}
        run.update(case={}, analysis={"semantics": {}}, requirements=[], confirmation=None)
        store.save_run(run)
        response = client.post(f"/api/runs/{run['run_id']}/confirm", json={"decision": "confirm"})
        assert response.status_code == 409
        assert "VALID" in response.json()["detail"]
        assert not store.confirmed_memory()


@pytest.mark.parametrize("damage", ["rejected", "no_review", "incomplete", "unreadable"])
def test_stale_memory_index_cannot_restore_ineligible_history(tmp_path, valid_snapshot, damage):
    store = Storage(tmp_path / "old-index.sqlite3")
    run = deepcopy(valid_snapshot)
    store.save_run(run)
    reviewed = store.confirm(run["run_id"], "confirm", "original review")
    if damage == "rejected":
        reviewed["confirmation"]["decision"] = "reject"
    elif damage == "no_review":
        reviewed["confirmation"] = None
    elif damage == "incomplete":
        reviewed["requirements"] = []
    payload = "broken historical json" if damage == "unreadable" else store._json(reviewed)
    with store._connect() as connection:
        connection.execute("UPDATE runs SET payload=? WHERE run_id=?", (payload, run["run_id"]))
    assert store.confirmed_memory() == []
    with store._connect() as connection:
        assert connection.execute("SELECT payload FROM runs WHERE run_id=?", (run["run_id"],)).fetchone()[0] == payload
        assert connection.execute("SELECT COUNT(*) FROM confirmed_memory").fetchone()[0] == 1


def test_memory_projection_uses_reviewed_snapshot_instead_of_stale_copy(tmp_path, valid_snapshot):
    store = Storage(tmp_path / "projection.sqlite3")
    store.save_run(valid_snapshot)
    reviewed = store.confirm(valid_snapshot["run_id"], "confirm", "canonical review")
    with store._connect() as connection:
        connection.execute("UPDATE confirmed_memory SET payload=?", ('{"requirements":[]}',))
    memory, = store.confirmed_memory()
    assert memory["requirements"] == reviewed["requirements"]
    assert memory["confirmation"] == reviewed["confirmation"]


def test_snapshot_cannot_change_its_case_or_creation_time(tmp_path):
    storage = Storage(tmp_path / "identity.sqlite3")
    run = {"run_id": "immutable", "case_id": "A24", "created_at": "day1", "status": "RECOVER"}
    storage.save_run(run)
    for change in ({"case_id": "OTHER"}, {"created_at": "day2"}):
        with pytest.raises(ValueError, match="identity"):
            storage.save_run({**run, **change})
    assert storage.get_run("immutable") == run


def test_history_projects_unverified_status_and_keeps_legacy_review(tmp_path):
    storage = Storage(tmp_path / "list.sqlite3")
    run = {"run_id": "old", "case_id": "A24", "created_at": "day1", "status": "VALID",
           "confirmation": "historical", "analysis": {"chart": ["raw evidence"]}}
    # Simulate a pre-existing record in the original database schema.
    with storage._connect() as conn:
        conn.execute("INSERT INTO runs VALUES(?, ?, ?, ?, ?)",
                     ("old", "A24", "day1", "VALID", storage._json(run)))
    assert storage.list_runs() == [{"run_id": "old", "case_id": "A24", "created_at": "day1",
                                    "status": "UNVERIFIED", "source_kind": None, "confirmation": "historical"}]


def test_history_rechecks_only_eligible_valid_records(tmp_path, valid_snapshot):
    storage = Storage(tmp_path / "list.sqlite3")
    for identifier, status in (("valid", "VALID"), ("unknown", "SOMETHING_ELSE"), ("failed", "RECOVER")):
        storage.save_run({**valid_snapshot, "run_id": identifier, "status": status})
    assert {r["run_id"]: r["status"] for r in storage.list_runs()} == {
        "valid": "VALID", "unknown": "UNVERIFIED", "failed": "RECOVER",
    }


def test_recovery_strategy_is_idempotent_and_survives_restart(tmp_path, recovered_snapshot):
    db = tmp_path / "strategies.sqlite3"
    store = Storage(db)
    assert store.recovery_strategies() == []
    run = {**recovered_snapshot, "run_id": "first"}
    store.save_run(run)
    store.save_run({**run, "run_id": "second"})
    assert Storage(db).recovery_strategies() == ["retry_sensing"]


def test_only_validated_recovery_is_saved_with_run(tmp_path, recovered_snapshot):
    db = tmp_path / "runs.sqlite3"
    store = Storage(db)
    run = {"run_id": "attempt", "case_id": "A24", "created_at": "2026-11-26T00:00:00Z",
           "status": "RECOVER", "validated_recovery_actions": ["repeat_observation"]}
    store.save_run(run)
    assert store.recovery_strategies() == []

    run["status"] = "VALID"
    store.save_run(run)
    restarted = Storage(db)
    assert restarted.get_run("attempt") == run
    assert restarted.recovery_strategies() == []

    run = {**recovered_snapshot, "run_id": "eligible"}
    restarted.save_run(run)
    assert restarted.recovery_strategies() == ["retry_sensing"]
    run["validated_recovery_actions"] = ["unobserved_action"]
    with pytest.raises(ValueError, match="attempt"):
        restarted.save_run(run)

    run["validated_recovery_actions"] = ["other_observation", " "]
    with pytest.raises(ValueError, match="nonempty"):
        store.save_run(run)
    assert restarted.get_run("eligible")["validated_recovery_actions"] == ["retry_sensing"]
    assert restarted.recovery_strategies() == ["retry_sensing"]
