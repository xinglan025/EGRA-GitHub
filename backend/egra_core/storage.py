"""SQLite history and explicitly confirmed retrieval memory, with atomic decisions."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from math import isfinite
from pathlib import Path
import sqlite3

from .context import matching_semantics
from .requirements import is_confirmable_snapshot, snapshot_status


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _finite_float(value):
    number = float(value)
    if not isfinite(number):
        raise ValueError("Non-finite sample in saved run")
    return number


def decode_snapshot(payload, run_id):
    try:
        record = json.loads(payload, parse_float=_finite_float, parse_constant=_finite_float)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("Saved run data is unreadable") from exc
    if not isinstance(record, dict) or record.get("run_id") != run_id:
        raise ValueError("Saved run identity is inconsistent")
    return record


class Storage:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY, case_id TEXT NOT NULL,
                    created_at TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS confirmed_memory (
                    run_id TEXT PRIMARY KEY REFERENCES runs(run_id), payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recovery_strategies (
                    action TEXT PRIMARY KEY
                );
            """)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:  # Commit on success, rollback on failure.
                yield conn
        finally:
            conn.close()  # SQLite's own transaction context does not close a connection.

    @staticmethod
    def _json(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)

    def save_run(self, run: dict):
        with self._connect() as conn:
            # Serialize an analysis retry with any review already in progress.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT payload FROM runs WHERE run_id=?", (run["run_id"],)).fetchone()
            if row:
                saved = decode_snapshot(row[0], run["run_id"])
                if (saved["case_id"], saved["created_at"]) != (run["case_id"], run["created_at"]):
                    raise ValueError("An existing run's identity cannot change")
                if saved.get("confirmation") is not None:
                    if {**run, "confirmation": saved["confirmation"]} != saved:
                        raise ValueError("A reviewed snapshot cannot be replaced")
                    return
            if run.get("confirmation") is not None:
                raise ValueError("Use confirm to record a review decision")
            conn.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET "
                "status=excluded.status, payload=excluded.payload",
                (run["run_id"], run["case_id"], run["created_at"], run["status"], self._json(run)),
            )
            actions = run.get("validated_recovery_actions")
            if actions and is_confirmable_snapshot(run):
                self._insert_recovery_strategies(conn, run, actions)

    def get_run(self, run_id: str):
        with self._connect() as conn:
            row = conn.execute("SELECT payload FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return decode_snapshot(row[0], run_id) if row else None

    def list_runs(self):
        with self._connect() as conn:
            rows = conn.execute("""
                SELECT run_id, case_id, created_at, payload FROM runs ORDER BY created_at DESC, rowid DESC
            """)
            summaries = []
            for run_id, case_id, created_at, payload in rows:
                try:
                    run = decode_snapshot(payload, run_id)
                except ValueError:
                    run = {}
                summaries.append({"run_id": run_id, "case_id": case_id, "created_at": created_at,
                                  "status": snapshot_status(run), "source_kind": run.get("source_kind"),
                                  "confirmation": run.get("confirmation")})
            return summaries

    def confirmed_memory(self):
        memory = []
        with self._connect() as conn:
            rows = conn.execute("""
                SELECT r.run_id, r.case_id, r.payload
                FROM confirmed_memory AS m JOIN runs AS r ON r.run_id = m.run_id
                WHERE r.status = 'VALID' ORDER BY m.rowid DESC
            """)
            for run_id, case_id, payload in rows:
                try:
                    run = decode_snapshot(payload, run_id)
                except ValueError:
                    continue
                if run.get("case_id") != case_id:
                    continue
                review = run.get("confirmation")
                if isinstance(review, dict) and review.get("decision") == "confirm" and is_confirmable_snapshot(run):
                    memory.append(self._memory_record(run))
        return memory

    @staticmethod
    def _memory_record(run):
        case = run["case"]
        memory = {"run_id": run["run_id"], "case_id": run["case_id"], "source_kind": run["source_kind"],
                  "semantics": matching_semantics(run), "requirements": run["requirements"],
                  "participant": case["participant"], "configuration": case["configuration"],
                  "task": case["task"], "side": case["side"], "product": case["product"],
                  "confirmation": run["confirmation"]}
        if "product_model" in case:
            memory["product_model"] = case["product_model"]
        return memory

    def recovery_strategies(self) -> list[str]:
        with self._connect() as conn:
            return [row[0] for row in conn.execute("SELECT action FROM recovery_strategies ORDER BY action")]

    @staticmethod
    def _insert_recovery_strategies(conn: sqlite3.Connection, run: dict, actions: list[str]) -> None:
        values = []
        if not isinstance(actions, list):
            raise ValueError("Recovery actions must be a list")
        for action in actions:
            if not isinstance(action, str) or not action.strip():
                raise ValueError("Recovery action must be a nonempty string")
            values.append((action.strip(),))
        attempted = [attempt["action"] for attempt in run.get("recovery_attempts", [])]
        requested = [step["next_action"] for step in run.get("validation_steps", []) if step["status"] == "RECOVER"]
        completed = sum(s["name"] == "recover" and s["status"] == "completed" for s in run["stages"])
        if (attempted != requested or len(attempted) != completed
                or actions != list(dict.fromkeys(attempted))):
            raise ValueError("Learned recovery actions must match completed attempts in the validation trace")
        conn.executemany("INSERT INTO recovery_strategies(action) VALUES (?) ON CONFLICT(action) DO NOTHING", values)

    def confirm(self, run_id: str, decision: str, notes: str = ""):
        if decision not in {"confirm", "reject"}:
            raise ValueError("Decision must be confirm or reject")
        with self._connect() as conn:
            # A single transaction serializes concurrent confirmation/withdrawal.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT payload FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if not row:
                raise KeyError(run_id)
            run = decode_snapshot(row[0], run_id)
            if decision == "confirm" and not is_confirmable_snapshot(run):
                raise ValueError("Only complete VALID runs with verified evidence and solver decisions can enter retrieval memory")
            run["confirmation"] = {"decision": decision, "notes": notes, "at": utc_now()}
            conn.execute("UPDATE runs SET payload=? WHERE run_id=?", (self._json(run), run_id))
            if decision == "confirm":
                conn.execute("INSERT INTO confirmed_memory VALUES (?, ?) ON CONFLICT(run_id) "
                             "DO UPDATE SET payload=excluded.payload", (run_id, self._json(self._memory_record(run))))
            else:
                conn.execute("DELETE FROM confirmed_memory WHERE run_id=?", (run_id,))
        return run
