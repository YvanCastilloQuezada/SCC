"""SCC Model Registry — almacenamiento SQLite endurecido."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from .model_registry_models import ModelCapability, RegisteredModel

DEFAULT_DB_PATH = Path("/home/arki/SCC/var/model_registry/scc_model_registry.db")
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

        # La lectura y la fusión deben ocurrir bajo el mismo bloqueo
        # de escritura para evitar actualizaciones perdidas.
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")

            existing = con.execute(
                "SELECT * FROM scc_model_registry WHERE model_id = ?",
                (model.model_id,),
            ).fetchone()

            incoming_caps = {
                cap.name: cap for cap in model.capabilities
            }

            if existing:
                old_caps_raw = json.loads(
                    existing["capabilities_json"] or "[]"
                )
                merged_caps = {
                    item["name"]: ModelCapability(
                        name=item["name"],
                        status=item["status"],
                        evidence=item.get("evidence"),
                    )
                    for item in old_caps_raw
                }

                priority = {
                    "declared": 1,
                    "inferred": 2,
                    "verified": 3,
                }

                for name, incoming in incoming_caps.items():
                    previous = merged_caps.get(name)

                    if previous is None:
                        merged_caps[name] = incoming
                        continue

                    old_priority = priority.get(previous.status, 0)
                    new_priority = priority.get(incoming.status, 0)

                    if new_priority > old_priority:
                        merged_caps[name] = ModelCapability(
                            name=name,
                            status=incoming.status,
                            evidence=incoming.evidence or previous.evidence,
                        )
                    elif new_priority == old_priority:
                        merged_caps[name] = ModelCapability(
                            name=name,
                            status=incoming.status,
                            evidence=incoming.evidence or previous.evidence,
                        )

                capabilities = [
                    cap.to_dict()
                    for cap in sorted(
                        merged_caps.values(), key=lambda item: item.name
                    )
                ]

                old_metadata = json.loads(
                    existing["metadata_json"] or "{}"
                )
                metadata = dict(old_metadata)
                metadata.update(model.metadata or {})

                registered_at = existing["registered_at"]
                last_verified_at = (
                    model.last_verified_at
                    if model.last_verified_at is not None
                    else existing["last_verified_at"]
                )

                def preserve_if_none(field: str):
                    incoming = getattr(model, field)
                    return (
                        incoming
                        if incoming is not None
                        else existing[field]
                    )

                provider_name = model.provider_name
                base_url = model.base_url
                family = preserve_if_none("family")
                context_window = preserve_if_none("context_window")
                max_output_tokens = preserve_if_none("max_output_tokens")
                quantization = preserve_if_none("quantization")
                parameters_billion = preserve_if_none("parameters_billion")

            else:
                capabilities = [
                    cap.to_dict()
                    for cap in sorted(
                        incoming_caps.values(), key=lambda item: item.name
                    )
                ]
                metadata = dict(model.metadata or {})
                registered_at = model.registered_at
                last_verified_at = model.last_verified_at
                provider_name = model.provider_name
                base_url = model.base_url
                family = model.family
                context_window = model.context_window
                max_output_tokens = model.max_output_tokens
                quantization = model.quantization
                parameters_billion = model.parameters_billion

            caps_json = json.dumps(capabilities, ensure_ascii=False)
            meta_json = json.dumps(metadata, ensure_ascii=False)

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
                    model.model_id,
                    provider_name,
                    base_url,
                    family,
                    context_window,
                    max_output_tokens,
                    quantization,
                    parameters_billion,
                    caps_json,
                    registered_at,
                    last_verified_at,
                    meta_json,
                ),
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
