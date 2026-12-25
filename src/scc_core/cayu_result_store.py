"""Durable SCC execution results stored alongside Cayu SQLite state."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _database_path() -> Path:
    configured = os.environ.get("CAYU_DB_PATH")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path("/home/arki/SCC/var/cayu/cayu.sqlite3")


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    for method in ("model_dump", "dict"):
        fn = getattr(value, method, None)
        if callable(fn):
            try:
                return _json_value(fn())
            except Exception:
                pass
    if hasattr(value, "__dict__"):
        try:
            return {
                str(k): _json_value(v)
                for k, v in vars(value).items()
                if not str(k).startswith("_")
            }
        except Exception:
            pass
    return {"type": type(value).__name__, "representation": str(value)[:4000]}


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), timeout=30)
    db.execute("PRAGMA busy_timeout=30000")
    db.execute("""
        CREATE TABLE IF NOT EXISTS scc_execution_results (
            task_id TEXT PRIMARY KEY,
            operation_id TEXT,
            status TEXT NOT NULL,
            events_json TEXT NOT NULL,
            result_json TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    return db


def save_execution(
    task_id: str,
    operation_id: str | None,
    status: str,
    events: list[Any],
    result: Any = None,
    error: str | None = None,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    events_json = json.dumps(
        _json_value(events), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=str,
    )
    result_json = None if result is None else json.dumps(
        _json_value(result), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=str,
    )
    with _connect() as db:
        db.execute("""
            INSERT INTO scc_execution_results
                (task_id, operation_id, status, events_json, result_json,
                 error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_id) DO UPDATE SET
                operation_id=excluded.operation_id,
                status=excluded.status,
                events_json=excluded.events_json,
                result_json=excluded.result_json,
                error=excluded.error,
                updated_at=excluded.updated_at
        """, (
            task_id, operation_id, status, events_json,
            result_json, error, now, now,
        ))


def get_execution(task_id: str) -> dict[str, Any] | None:
    with _connect() as db:
        row = db.execute("""
            SELECT task_id, operation_id, status, events_json,
                   result_json, error, created_at, updated_at
            FROM scc_execution_results WHERE task_id=?
        """, (task_id,)).fetchone()
    if row is None:
        return None
    return {
        "task_id": row[0],
        "operation_id": row[1],
        "execution_result_status": row[2],
        "events": json.loads(row[3]),
        "result": json.loads(row[4]) if row[4] else None,
        "execution_error": row[5],
        "created_at": row[6],
        "updated_at": row[7],
    }
