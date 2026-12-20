"""Tests for SCC's persistent execution motor registry."""
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import AuthorizationError, ConflictError
from scc_core.identity import AuthenticatedPrincipal
from scc_core.motor_registry import MotorRegistry


class MotorRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = MotorRegistry(Path(self.temp.name) / "scc.sqlite3")
        self.registry.register_motor("motor-cayu-1", "cayu-opencode-ecc", created_by="bootstrap")
        self.registry.register_motor("motor-opencode-2", "opencode-ecc", created_by="bootstrap")

    def tearDown(self):
        self.temp.cleanup()

    def test_dispatch_target_must_be_registered_and_active(self):
        motor = self.registry.require_active_motor("motor-cayu-1")
        self.assertEqual(motor.status, "ACTIVE")
        with self.assertRaises(AuthorizationError):
            self.registry.require_active_motor("client-invented-motor")
        self.registry.set_motor_status(
            "motor-cayu-1", "SUSPENDED", changed_by="scc-admin", reason="maintenance"
        )
        with self.assertRaises(AuthorizationError):
            self.registry.require_active_motor("motor-cayu-1")

    def test_registry_rejects_ephemeral_memory_database(self):
        with self.assertRaises(Exception):
            MotorRegistry(":memory:")

    def test_verified_identity_resolves_only_to_persisted_motor(self):
        self.registry.bind_principal(
            "workload-issuer", "cayu-worker-1", "motor-cayu-1", created_by="scc-admin"
        )
        principal = AuthenticatedPrincipal(
            "cayu-worker-1", frozenset({"execution:worker"}),
            "workload-issuer", "motor-cayu-1",
        )
        binding = self.registry.assert_principal_binding(principal)
        self.assertEqual(binding.motor_id, "motor-cayu-1")

    def test_rejects_unregistered_or_client_asserted_motor(self):
        principal = AuthenticatedPrincipal(
            "unknown-worker", frozenset({"execution:worker"}),
            "workload-issuer", "motor-cayu-1",
        )
        with self.assertRaises(AuthorizationError):
            self.registry.assert_principal_binding(principal)

    def test_principal_cannot_be_active_in_two_motors(self):
        self.registry.bind_principal(
            "workload-issuer", "worker-1", "motor-cayu-1", created_by="scc-admin"
        )
        with self.assertRaises(ConflictError):
            self.registry.bind_principal(
                "workload-issuer", "worker-1", "motor-opencode-2", created_by="scc-admin"
            )

    def test_revocation_fails_closed_and_rebinding_is_a_new_record(self):
        first = self.registry.bind_principal(
            "workload-issuer", "worker-1", "motor-cayu-1", created_by="scc-admin"
        )
        revoked = self.registry.revoke_binding(
            "workload-issuer", "worker-1", revoked_by="scc-admin",
            reason="credential rotation",
        )
        self.assertEqual(revoked.status, "REVOKED")
        with self.assertRaises(AuthorizationError):
            self.registry.resolve("workload-issuer", "worker-1")
        second = self.registry.bind_principal(
            "workload-issuer", "worker-1", "motor-opencode-2", created_by="scc-admin"
        )
        self.assertNotEqual(first.binding_id, second.binding_id)
        self.assertEqual(second.motor_id, "motor-opencode-2")

    def test_suspended_and_revoked_motors_cannot_resolve(self):
        self.registry.bind_principal(
            "workload-issuer", "worker-1", "motor-cayu-1", created_by="scc-admin"
        )
        self.registry.set_motor_status(
            "motor-cayu-1", "SUSPENDED", changed_by="scc-admin", reason="maintenance"
        )
        with self.assertRaises(AuthorizationError):
            self.registry.resolve("workload-issuer", "worker-1")
        self.registry.set_motor_status(
            "motor-cayu-1", "REVOKED", changed_by="scc-admin", reason="retired"
        )
        with self.assertRaises(ConflictError):
            self.registry.set_motor_status(
                "motor-cayu-1", "ACTIVE", changed_by="scc-admin", reason="not allowed"
            )

    def test_audit_events_are_append_only(self):
        with self.assertRaises(Exception):
            with self.registry._connect() as conn:
                conn.execute("UPDATE motor_registry_events SET event_type='tampered'")


if __name__ == "__main__":
    unittest.main()
