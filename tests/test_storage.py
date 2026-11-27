"""Recovery memory and run state share a durable SQLite transaction."""
import pytest

from egra_core.storage import Storage


def test_recovery_strategy_is_idempotent_and_survives_restart(tmp_path):
    db = tmp_path / "strategies.sqlite3"
    store = Storage(db)
    assert store.recovery_strategies() == []
    run = {"run_id": "first", "case_id": "A24", "created_at": "2026-11-26T00:00:00Z",
           "status": "VALID", "validated_recovery_actions": ["repeat_observation"]}
    store.save_run(run)
    store.save_run({**run, "run_id": "second"})
    assert Storage(db).recovery_strategies() == ["repeat_observation"]


def test_only_validated_recovery_is_saved_with_run(tmp_path):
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
    assert restarted.recovery_strategies() == ["repeat_observation"]

    run["validated_recovery_actions"] = ["other_observation", " "]
    with pytest.raises(ValueError, match="nonempty"):
        store.save_run(run)
    assert restarted.get_run("attempt")["validated_recovery_actions"] == ["repeat_observation"]
    assert restarted.recovery_strategies() == ["repeat_observation"]
