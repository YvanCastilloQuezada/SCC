from __future__ import annotations

import unittest

from scc_core.api import _resolve_execution_authorization_ref
from scc_core.errors import AuthorizationError, RuntimeUnavailableError


class ExecutionAuthorizationReferenceTests(unittest.TestCase):
    def test_missing_cayu_resolver_blocks_dispatch(self):
        with self.assertRaises(RuntimeUnavailableError):
            _resolve_execution_authorization_ref(None, {"snapshot_digest": "sha256:test"})

    def test_resolver_receives_snapshot_bound_context_and_returns_reference(self):
        expected = {
            "project_id": "project-1",
            "plan_id": "plan-1",
            "task_id": "task-1",
            "principal_id": "principal-1",
            "action": "opportunity.evaluate",
            "idempotency_key": "idem-1",
            "snapshot_id": "pcs-1",
            "snapshot_digest": "sha256:abc",
            "baseline_approval_ref": "baseline-approval-1",
            "expires_at": "2030-01-01T00:00:00+00:00",
        }
        seen = {}

        def resolver(context):
            seen.update(context)
            return "cayu-preauthorization-1"

        result = _resolve_execution_authorization_ref(resolver, expected)
        self.assertEqual(result, "cayu-preauthorization-1")
        self.assertEqual(seen, expected)

    def test_empty_or_malformed_reference_is_rejected(self):
        for value in (None, "", "   ", 123, "bad\nreference"):
            with self.subTest(value=value):
                with self.assertRaises(AuthorizationError):
                    _resolve_execution_authorization_ref(lambda _context: value, {})

    def test_oversized_reference_is_rejected(self):
        with self.assertRaises(AuthorizationError):
            _resolve_execution_authorization_ref(lambda _context: "x" * 513, {})


if __name__ == "__main__":
    unittest.main()
