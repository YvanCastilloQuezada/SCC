from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scc_core.opc_foundation import (
    OPCFoundation, ConflictError, NotFoundError, ValidationError,
)


class OPCFoundationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = OPCFoundation(Path(self.tmp.name) / "opc.sqlite3")
        ids = self.db.create_company("Empresa OPC", "Propietario")
        self.owner_id = ids["owner_id"]
        self.position = self.db.create_position("CFO", "Dirección Financiera")
        self.agent = self.db.register_agent(
            "finance-agent", "Agente financiero", provider="local", model_ref="model-a"
        )
        self.db.assign_agent(self.agent, self.position)

    def test_company_is_singleton_and_owner_is_created(self):
        with self.assertRaises(ConflictError):
            self.db.create_company("Segunda empresa", "Otro propietario")
        events = self.db.list_audit_events()
        self.assertTrue(any(e["action"] == "company.created" for e in events))

    def test_default_deny_then_explicit_grant_allows_exact_scope(self):
        denied = self.db.authorize(self.agent, "finance.report", "budget:2026")
        self.assertEqual(denied["decision"], "DENY")
        self.db.grant_permission(
            self.agent, self.position, "finance.report", resource_scope="budget:2026"
        )
        self.assertEqual(
            self.db.authorize(self.agent, "finance.report", "budget:2026")["decision"],
            "ALLOW",
        )
        self.assertEqual(
            self.db.authorize(self.agent, "finance.report", "budget:2027")["decision"],
            "DENY",
        )

    def test_approval_policy_requires_human_decision(self):
        self.db.grant_permission(self.agent, self.position, "finance.commit", resource_scope="*")
        self.db.add_approval_policy("finance.commit")
        result = self.db.authorize(self.agent, "finance.commit", "purchase:123")
        self.assertEqual(result["decision"], "REQUIRES_APPROVAL")
        approval_id = self.db.request_approval(
            self.agent, "finance.commit", "purchase:123"
        )
        self.db.decide_approval(approval_id, approved=False, decided_by=self.owner_id,
                                note="No autorizado")
        with self.assertRaises(ConflictError):
            self.db.decide_approval(approval_id, approved=True, decided_by=self.owner_id)

    def test_agent_cannot_be_assigned_across_company_or_without_position(self):
        other = self.db.register_agent("other", "Otro agente")
        with self.assertRaises(ValidationError):
            self.db.grant_permission(other, self.position, "admin.all")
        with self.assertRaises(NotFoundError):
            self.db.assign_agent("missing", self.position)

    def test_duplicate_agent_key_is_rejected(self):
        with self.assertRaises(ConflictError):
            self.db.register_agent("finance-agent", "Duplicado")

    def test_audit_records_denials_and_approvals(self):
        self.db.authorize(self.agent, "unknown.action", "resource:1")
        events = self.db.list_audit_events()
        self.assertTrue(any(e["decision"] == "DENY" for e in events))
        self.assertTrue(all(e["details_json"] is not None for e in events))

    def test_invalid_country_currency_and_limit_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.db.create_company("Bad", "Owner", country_code="PER")
        with self.assertRaises(ValidationError):
            self.db.list_audit_events(limit=1001)


if __name__ == "__main__":
    unittest.main()
