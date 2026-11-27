"""SQLite history and explicitly confirmed retrieval memory, with atomic decisions."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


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
            conn.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET "
                "status=excluded.status, payload=excluded.payload",
                (run["run_id"], run["case_id"], run["created_at"], run["status"], self._json(run)),
            )
            actions = run.get("validated_recovery_actions")
            if run["status"] == "VALID" and actions:
                self._insert_recovery_strategies(conn, actions)

    def get_run(self, run_id: str):
        with self._connect() as conn:
            row = conn.execute("SELECT payload FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_runs(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT payload FROM runs ORDER BY created_at DESC, rowid DESC").fetchall()
        fields = ("run_id", "case_id", "created_at", "source_kind", "status", "confirmation")
        return [{key: run.get(key) for key in fields} for run in (json.loads(row[0]) for row in rows)]

    def confirmed_memory(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT payload FROM confirmed_memory ORDER BY rowid DESC").fetchall()
        return [json.loads(row[0]) for row in rows]

    def recovery_strategies(self) -> list[str]:
        with self._connect() as conn:
            return [row[0] for row in conn.execute("SELECT action FROM recovery_strategies ORDER BY action")]

    @staticmethod
    def _insert_recovery_strategies(conn: sqlite3.Connection, actions: list[str]) -> None:
        values = []
        for action in actions:
            if not isinstance(action, str) or not action.strip():
                raise ValueError("Recovery action must be a nonempty string")
            values.append((action.strip(),))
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
            run = json.loads(row[0])
            if decision == "confirm" and run["status"] != "VALID":
                raise ValueError("Only VALID runs can be confirmed into retrieval memory")
            run["confirmation"] = {"decision": decision, "notes": notes, "at": utc_now()}
            conn.execute("UPDATE runs SET payload=? WHERE run_id=?", (self._json(run), run_id))
            if decision == "confirm":
                case = run["case"]
                memory = {"run_id": run_id, "case_id": run["case_id"], "source_kind": "synthetic",
                          "semantics": run["analysis"]["semantics"], "requirements": run["requirements"],
                          "participant": case.get("participant", {}), "configuration": case.get("configuration"),
                          "task": case.get("task"), "side": case.get("side"), "product": case.get("product", {}),
                          "confirmation": run["confirmation"]}
                if "product_model" in case:
                    memory["product_model"] = case["product_model"]
                conn.execute("INSERT INTO confirmed_memory VALUES (?, ?) ON CONFLICT(run_id) "
                             "DO UPDATE SET payload=excluded.payload", (run_id, self._json(memory)))
            else:
                conn.execute("DELETE FROM confirmed_memory WHERE run_id=?", (run_id,))
        return run
