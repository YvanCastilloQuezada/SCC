"""Project-scoped trust registry for federated SCC peers.

This registry stores peer identity and authorization metadata only. It never
stores shared secrets, verifies network signatures, dispatches work, or grants
runtime permissions by itself. Callers must authenticate the transport with
SCC's workload verifier and then apply this registry's scope decision.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .errors import ConflictError, NotFoundError, ValidationError
from .models import new_id, utc_now

_KEY_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")
_PEER_STATES = frozenset({"ACTIVE", "SUSPENDED", "REVOKED"})
_CAPABILITY = re.compile(r"^[a-z][a-z0-9:._-]{0,95}$")


@dataclass(frozen=True, slots=True)
class FederatedPeer:
    peer_id: str
    issuer: str
    subject: str
    endpoint: str
    credential_key_id: str
    credential_fingerprint: str
    project_ids: tuple[str, ...]
    capabilities: tuple[str, ...]
    status: str
    registered_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class FederationEvent:
    event_id: str
    peer_id: str
    event_type: str
    occurred_at: str
    payload_json: str


class FederatedPeerRegistry:
    """Append-only peer registry with explicit project and capability scopes."""

    SCHEMA_VERSION = 1

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database == ":memory:":
            raise ValidationError("Federated peer registry requires a file-backed canonical database")
        Path(self.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _initialize(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS federation_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS federated_peers (
                    peer_id TEXT PRIMARY KEY,
                    issuer TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    credential_key_id TEXT NOT NULL,
                    credential_fingerprint TEXT NOT NULL,
                    project_ids_json TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('ACTIVE','SUSPENDED','REVOKED')),
                    registered_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(issuer, subject),
                    UNIQUE(peer_id, peer_id)
                );
                CREATE INDEX IF NOT EXISTS idx_federated_peers_status
                    ON federated_peers(status, updated_at);
                CREATE TABLE IF NOT EXISTS federation_events (
                    event_id TEXT PRIMARY KEY,
                    peer_id TEXT NOT NULL REFERENCES federated_peers(peer_id),
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_federation_events_peer
                    ON federation_events(peer_id, occurred_at);
                CREATE TRIGGER IF NOT EXISTS federation_events_no_update
                BEFORE UPDATE ON federation_events BEGIN
                    SELECT RAISE(ABORT, 'Federation events are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS federation_events_no_delete
                BEFORE DELETE ON federation_events BEGIN
                    SELECT RAISE(ABORT, 'Federation events are append-only');
                END;
            """)
            conn.execute(
                "INSERT OR IGNORE INTO federation_meta(key,value) VALUES('schema_version',?)",
                (str(self.SCHEMA_VERSION),),
            )
            version = int(conn.execute(
                "SELECT value FROM federation_meta WHERE key='schema_version'"
            ).fetchone()["value"])
            if version != self.SCHEMA_VERSION:
                raise RuntimeError(f"Unsupported federation schema {version}")

    @staticmethod
    def _endpoint(value: str) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > 2048:
            raise ValidationError("endpoint must contain 1..2048 characters")
        parsed = urlsplit(value.strip())
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
        ):
            raise ValidationError("federation endpoints require HTTPS (HTTP is allowed only on loopback)")
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValidationError("endpoint must not contain credentials, query, or fragment")
        return value.strip().rstrip("/")

    @staticmethod
    def _peer(row: sqlite3.Row) -> FederatedPeer:
        return FederatedPeer(
            peer_id=row["peer_id"], issuer=row["issuer"], subject=row["subject"],
            endpoint=row["endpoint"], credential_key_id=row["credential_key_id"],
            credential_fingerprint=row["credential_fingerprint"],
            project_ids=tuple(json.loads(row["project_ids_json"])),
            capabilities=tuple(json.loads(row["capabilities_json"])),
            status=row["status"], registered_at=row["registered_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _event(conn: sqlite3.Connection, peer_id: str, event_type: str, payload: dict) -> None:
        conn.execute(
            "INSERT INTO federation_events VALUES(?,?,?,?,?)",
            (new_id("fev"), peer_id, event_type, utc_now(),
             json.dumps(payload, sort_keys=True, separators=(",", ":"))),
        )

    def register_peer(
        self, *, issuer: str, subject: str, endpoint: str, credential_key_id: str,
        credential_fingerprint: str, project_ids: list[str], capabilities: list[str],
    ) -> tuple[FederatedPeer, bool]:
        for name, value in (("issuer", issuer), ("subject", subject)):
            if not isinstance(value, str) or not value.strip() or len(value) > 256:
                raise ValidationError(f"{name} must contain 1..256 characters")
        if not isinstance(credential_key_id, str) or not _KEY_ID.fullmatch(credential_key_id):
            raise ValidationError("credential_key_id is invalid")
        if not isinstance(credential_fingerprint, str) or not _FINGERPRINT.fullmatch(credential_fingerprint):
            raise ValidationError("credential_fingerprint must be lowercase SHA-256 hex")
        normalized_endpoint = self._endpoint(endpoint)
        if not isinstance(project_ids, list) or not project_ids or any(
            not isinstance(p, str) or not p.strip() for p in project_ids
        ):
            raise ValidationError("project_ids must be a non-empty explicit list; wildcards are forbidden")
        projects = sorted(set(p.strip() for p in project_ids))
        if "*" in projects:
            raise ValidationError("wildcard project scope is forbidden")
        if not isinstance(capabilities, list) or not capabilities or any(
            not isinstance(c, str) or not _CAPABILITY.fullmatch(c) for c in capabilities
        ):
            raise ValidationError("capabilities must be a non-empty list of valid capability identifiers")
        caps = sorted(set(capabilities))
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in projects)
            found = {r["project_id"] for r in conn.execute(
                f"SELECT project_id FROM projects WHERE project_id IN ({placeholders})", projects
            ).fetchall()}
            if found != set(projects):
                raise NotFoundError("One or more federation project scopes do not exist in SCC")
            existing = conn.execute(
                "SELECT * FROM federated_peers WHERE issuer=? AND subject=?",
                (issuer.strip(), subject.strip()),
            ).fetchone()
            if existing is not None:
                peer = self._peer(existing)
                requested = (normalized_endpoint, credential_key_id, credential_fingerprint,
                             tuple(projects), tuple(caps))
                current = (peer.endpoint, peer.credential_key_id, peer.credential_fingerprint,
                           peer.project_ids, peer.capabilities)
                if requested != current:
                    raise ConflictError("Federated peer already exists with different trust metadata")
                conn.commit()
                return peer, False
            now = utc_now()
            peer_id = new_id("peer")
            conn.execute(
                """INSERT INTO federated_peers VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (peer_id, issuer.strip(), subject.strip(), normalized_endpoint,
                 credential_key_id, credential_fingerprint, json.dumps(projects),
                 json.dumps(caps), "ACTIVE", now, now),
            )
            self._event(conn, peer_id, "peer.registered", {
                "issuer": issuer.strip(), "subject": subject.strip(),
                "credential_key_id": credential_key_id,
                "credential_fingerprint": credential_fingerprint,
                "project_ids": projects, "capabilities": caps,
            })
            row = conn.execute("SELECT * FROM federated_peers WHERE peer_id=?", (peer_id,)).fetchone()
            conn.commit()
            return self._peer(row), True

    def get_peer(self, peer_id: str) -> FederatedPeer:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM federated_peers WHERE peer_id=?", (peer_id,)).fetchone()
        if row is None:
            raise NotFoundError("Federated peer not found")
        return self._peer(row)

    def list_peers(self, *, status: str | None = None) -> list[FederatedPeer]:
        if status is not None and status not in _PEER_STATES:
            raise ValidationError("unsupported peer status")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM federated_peers" + (" WHERE status=?" if status else "")
                + " ORDER BY registered_at, peer_id", (() if status is None else (status,))
            ).fetchall()
        return [self._peer(row) for row in rows]

    def authorize(
        self, *, issuer: str, subject: str, credential_key_id: str,
        credential_fingerprint: str, project_id: str, capability: str,
    ) -> FederatedPeer:
        """Authorize an already-authenticated peer for one exact project/capability."""
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id is required")
        if not isinstance(capability, str) or not _CAPABILITY.fullmatch(capability):
            raise ValidationError("capability is invalid")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM federated_peers WHERE issuer=? AND subject=?",
                (issuer, subject),
            ).fetchone()
        if row is None:
            raise NotFoundError("Federated peer is not registered")
        peer = self._peer(row)
        if peer.status != "ACTIVE":
            raise ConflictError("Federated peer is not active")
        if (peer.credential_key_id != credential_key_id
                or not hashlib.sha256(peer.credential_fingerprint.encode()).digest()
                == hashlib.sha256(credential_fingerprint.encode()).digest()):
            raise ConflictError("Federated peer credential binding does not match")
        if project_id not in peer.project_ids:
            raise ConflictError("Federated peer is not scoped to this project")
        if capability not in peer.capabilities:
            raise ConflictError("Federated peer lacks the requested capability")
        return peer

    def set_status(self, *, peer_id: str, status: str, reason: str) -> FederatedPeer:
        if status not in _PEER_STATES:
            raise ValidationError("unsupported peer status")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1024:
            raise ValidationError("status reason must contain 1..1024 characters")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM federated_peers WHERE peer_id=?", (peer_id,)).fetchone()
            if row is None:
                raise NotFoundError("Federated peer not found")
            current = row["status"]
            if current == "REVOKED" and status != "REVOKED":
                raise ConflictError("Revoked federation trust is terminal; register a new peer identity")
            if current == status:
                conn.commit()
                return self._peer(row)
            now = utc_now()
            conn.execute("UPDATE federated_peers SET status=?,updated_at=? WHERE peer_id=?",
                         (status, now, peer_id))
            self._event(conn, peer_id, "peer.status_changed", {
                "from": current, "to": status, "reason": reason.strip(),
            })
            updated = conn.execute("SELECT * FROM federated_peers WHERE peer_id=?", (peer_id,)).fetchone()
            conn.commit()
            return self._peer(updated)

    def list_events(self, peer_id: str) -> list[FederationEvent]:
        with closing(self._connect()) as conn:
            if conn.execute("SELECT 1 FROM federated_peers WHERE peer_id=?", (peer_id,)).fetchone() is None:
                raise NotFoundError("Federated peer not found")
            rows = conn.execute(
                "SELECT * FROM federation_events WHERE peer_id=? ORDER BY occurred_at,event_id",
                (peer_id,),
            ).fetchall()
        return [FederationEvent(r["event_id"], r["peer_id"], r["event_type"],
                                r["occurred_at"], r["payload_json"]) for r in rows]
