from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ConflictError, NotFoundError, ValidationError
from scc_core.federation_registry import FederatedPeerRegistry
from scc_core.store import SQLiteStore


class FederatedPeerRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Federation scope")
        self.other = self.core.create_project("Other project")
        self.registry = FederatedPeerRegistry(self.database)
        self.values = {
            "issuer": "https://partner.example/issuer",
            "subject": "agent:urban-planning",
            "endpoint": "https://partner.example/scc",
            "credential_key_id": "partner-key-01",
            "credential_fingerprint": "a" * 64,
            "project_ids": [self.project.project_id],
            "capabilities": ["project:read", "task:propose"],
        }

    def tearDown(self):
        self.temp.cleanup()

    def register(self, **overrides):
        values = dict(self.values)
        values.update(overrides)
        return self.registry.register_peer(**values)

    def test_registration_is_scoped_and_audited(self):
        peer, created = self.register()
        self.assertTrue(created)
        self.assertEqual(peer.status, "ACTIVE")
        self.assertEqual(peer.project_ids, (self.project.project_id,))
        events = self.registry.list_events(peer.peer_id)
        self.assertEqual([event.event_type for event in events], ["peer.registered"])

    def test_exact_registration_retry_is_idempotent(self):
        first, created = self.register()
        second, created_again = self.register()
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.peer_id, second.peer_id)

    def test_changed_trust_metadata_cannot_overwrite_peer(self):
        self.register()
        with self.assertRaises(ConflictError):
            self.register(capabilities=["project:admin"])

    def test_unknown_project_scope_is_rejected(self):
        with self.assertRaises(NotFoundError):
            self.register(project_ids=["project-does-not-exist"])

    def test_wildcard_scope_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.register(project_ids=["*"])

    def test_external_http_endpoint_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.register(endpoint="http://partner.example/scc")

    def test_loopback_http_is_allowed_for_local_development(self):
        peer, _ = self.register(endpoint="http://127.0.0.1:9100")
        self.assertEqual(peer.endpoint, "http://127.0.0.1:9100")

    def test_authorization_requires_exact_project_and_capability(self):
        peer, _ = self.register()
        allowed = self.registry.authorize(
            issuer=self.values["issuer"],
            subject=self.values["subject"],
            credential_key_id=self.values["credential_key_id"],
            credential_fingerprint=self.values["credential_fingerprint"],
            project_id=self.project.project_id,
            capability="task:propose",
        )
        self.assertEqual(allowed.peer_id, peer.peer_id)
        with self.assertRaises(ConflictError):
            self.registry.authorize(
                issuer=self.values["issuer"], subject=self.values["subject"],
                credential_key_id=self.values["credential_key_id"],
                credential_fingerprint=self.values["credential_fingerprint"],
                project_id=self.other.project_id, capability="task:propose",
            )
        with self.assertRaises(ConflictError):
            self.registry.authorize(
                issuer=self.values["issuer"], subject=self.values["subject"],
                credential_key_id=self.values["credential_key_id"],
                credential_fingerprint=self.values["credential_fingerprint"],
                project_id=self.project.project_id, capability="execution:dispatch",
            )

    def test_credential_fingerprint_mismatch_is_denied(self):
        self.register()
        with self.assertRaises(ConflictError):
            self.registry.authorize(
                issuer=self.values["issuer"], subject=self.values["subject"],
                credential_key_id=self.values["credential_key_id"],
                credential_fingerprint="b" * 64,
                project_id=self.project.project_id, capability="task:propose",
            )

    def test_suspended_peer_is_denied(self):
        peer, _ = self.register()
        self.registry.set_status(peer_id=peer.peer_id, status="SUSPENDED", reason="security review")
        with self.assertRaises(ConflictError):
            self.registry.authorize(
                issuer=self.values["issuer"], subject=self.values["subject"],
                credential_key_id=self.values["credential_key_id"],
                credential_fingerprint=self.values["credential_fingerprint"],
                project_id=self.project.project_id, capability="task:propose",
            )

    def test_revocation_is_terminal(self):
        peer, _ = self.register()
        self.registry.set_status(peer_id=peer.peer_id, status="REVOKED", reason="contract ended")
        with self.assertRaises(ConflictError):
            self.registry.set_status(peer_id=peer.peer_id, status="ACTIVE", reason="attempted reactivation")

    def test_registry_events_are_append_only(self):
        peer, _ = self.register()
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE federation_events SET event_type='rewritten' WHERE peer_id=?",
                    (peer.peer_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute("DELETE FROM federation_events WHERE peer_id=?", (peer.peer_id,))


if __name__ == "__main__":
    unittest.main()
