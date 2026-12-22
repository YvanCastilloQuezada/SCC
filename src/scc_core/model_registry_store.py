"""SCC Model Registry — almacenamiento SQLite endurecido."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from .model_registry_models import ModelCapability, RegisteredModel

DEFAULT_DB_PATH = Path("/home/arki/SCC/var/model_registry/scc_model_registry.db")
DISCOVERY_METADATA_KEYS = frozenset({"discovery_v3", "discovery_v4", "discovery_v5", "discovery_v6", "discovery_coordinator"})
_MODEL_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,128}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS scc_model_registry (
    model_id TEXT PRIMARY KEY,
    provider_name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    family TEXT,
    context_window INTEGER,
    max_output_tokens INTEGER,
    quantization TEXT,
    parameters_billion REAL,
    capabilities_json TEXT NOT NULL DEFAULT '[]',
    registered_at TEXT NOT NULL,
    last_verified_at TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_registry_provider ON scc_model_registry(provider_name);
CREATE INDEX IF NOT EXISTS idx_registry_base_url ON scc_model_registry(base_url);
CREATE INDEX IF NOT EXISTS idx_registry_family ON scc_model_registry(family);
"""


def validate_model_id(model_id: str) -> None:
    if not _MODEL_ID_RE.match(model_id):
        raise ValueError(
            f"model_id inválido: {model_id!r}. Debe coincidir con [a-zA-Z0-9._-]{{1,128}}"
        )


class ModelRegistryStore:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("PRAGMA foreign_keys=ON")
        return con

    def _ensure_schema(self) -> None:
        with self._connect() as con:
            con.executescript(SCHEMA)

    def register(self, model: RegisteredModel) -> None:
        validate_model_id(model.model_id)
        caps = json.dumps([c.to_dict() for c in model.capabilities], ensure_ascii=False)
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            existing = con.execute("SELECT metadata_json FROM scc_model_registry WHERE model_id = ?", (model.model_id,)).fetchone()
            merged_metadata = dict(model.metadata or {})
            if existing:
                stored_metadata = json.loads(existing["metadata_json"] or "{}")
                if not isinstance(stored_metadata, dict):
                    raise ValueError("stored model metadata must be a JSON object")
                # Discovery reports are append/update-only through update_metadata().
                # A stale RegisteredModel must not erase or roll them back.
                for key in DISCOVERY_METADATA_KEYS:
                    if key in stored_metadata:
                        merged_metadata[key] = stored_metadata[key]
            meta = json.dumps(merged_metadata, ensure_ascii=False)
            con.execute(
                """
                INSERT INTO scc_model_registry (
                    model_id, provider_name, base_url, family,
                    context_window, max_output_tokens, quantization,
                    parameters_billion, capabilities_json, registered_at,
                    last_verified_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(model_id) DO UPDATE SET
                    provider_name=excluded.provider_name,
                    base_url=excluded.base_url,
                    family=excluded.family,
                    context_window=excluded.context_window,
                    max_output_tokens=excluded.max_output_tokens,
                    quantization=excluded.quantization,
                    parameters_billion=excluded.parameters_billion,
                    capabilities_json=excluded.capabilities_json,
                    registered_at=excluded.registered_at,
                    last_verified_at=excluded.last_verified_at,
                    metadata_json=excluded.metadata_json
                """,
                (
                    model.model_id, model.provider_name, model.base_url, model.family,
                    model.context_window, model.max_output_tokens, model.quantization,
                    model.parameters_billion, caps, model.registered_at,
                    model.last_verified_at, meta,
                ),
            )


    def update_metadata(self, model_id: str, updates: dict[str, Any]) -> None:
        """Atomically merge approved discovery reports without replacing model fields."""
        validate_model_id(model_id)
        if not isinstance(updates, dict) or not updates:
            raise ValueError("updates must be a non-empty object")
        unknown = set(updates) - DISCOVERY_METADATA_KEYS
        if unknown:
            raise ValueError("metadata keys are not writable through this method: " + ", ".join(sorted(unknown)))
        encoded_updates = json.dumps(updates, ensure_ascii=False)
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT metadata_json FROM scc_model_registry WHERE model_id = ?", (model_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"model not registered: {model_id}")
            metadata = json.loads(row["metadata_json"] or "{}")
            if not isinstance(metadata, dict):
                raise ValueError("stored model metadata must be a JSON object")
            metadata.update(json.loads(encoded_updates))
            con.execute(
                "UPDATE scc_model_registry SET metadata_json = ? WHERE model_id = ?",
                (json.dumps(metadata, ensure_ascii=False), model_id),
            )

    def get(self, model_id: str) -> RegisteredModel | None:
        validate_model_id(model_id)
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM scc_model_registry WHERE model_id = ?", (model_id,)
            ).fetchone()
        return self._row_to_model(row) if row else None

    def list(self) -> list[RegisteredModel]:
        with self._connect() as con:
            rows = con.execute(
                "SELECT * FROM scc_model_registry ORDER BY model_id"
            ).fetchall()
        return [self._row_to_model(r) for r in rows]

    def resolve(self, provider_name: str, model_name: str) -> RegisteredModel | None:
        validate_model_id(model_name)
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM scc_model_registry WHERE provider_name = ? AND model_id = ?",
                (provider_name, model_name),
            ).fetchone()
        return self._row_to_model(row) if row else None

    def health(self) -> dict[str, Any]:
        try:
            with self._connect() as con:
                count = con.execute(
                    "SELECT COUNT(*) FROM scc_model_registry"
                ).fetchone()[0]
                integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
            return {
                "db": "ok",
                "integrity": integrity,
                "model_count": count,
                "db_path": str(self.db_path),
            }
        except Exception as exc:
            return {"db": "error", "error": str(exc)}

    def _row_to_model(self, row: sqlite3.Row) -> RegisteredModel:
        caps_raw = json.loads(row["capabilities_json"] or "[]")
        caps = [
            ModelCapability(
                name=c["name"], status=c["status"], evidence=c.get("evidence")
            )
            for c in caps_raw
        ]
        return RegisteredModel(
            model_id=row["model_id"],
            provider_name=row["provider_name"],
            base_url=row["base_url"],
            family=row["family"],
            context_window=row["context_window"],
            max_output_tokens=row["max_output_tokens"],
            quantization=row["quantization"],
            parameters_billion=row["parameters_billion"],
            capabilities=caps,
            registered_at=row["registered_at"],
            last_verified_at=row["last_verified_at"],
            metadata=json.loads(row["metadata_json"] or "{}"),
        )
