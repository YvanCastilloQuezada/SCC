from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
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

    def _delegation_contract(self):
        return self.db.create_agent_contract(
            self.agent, self.position, purpose="Gestión financiera",
            responsibilities=["Evaluar decisiones financieras"],
            objectives=[], constraints=["Respetar límites delegados"], metrics=[],
        )

    def test_delegation_allows_exact_amount_boundary_but_does_not_grant_execution_permission(self):
        self._delegation_contract()
        delegation = self.db.grant_delegation(
            "BUDGET_ADJUSTMENT", target_type="AGENT", target_id=self.agent,
            resource_scope="budget:2027", limits={"max_amount": 1000, "currency": "PEN"},
            granted_by=self.owner_id, reason="Ajustes presupuestarios acotados",
        )
        result = self.db.evaluate_delegated_decision(
            self.agent, "BUDGET_ADJUSTMENT", "budget:2027", amount=1000, currency="PEN",
        )
        self.assertEqual(result["decision"], "ALLOW")
        self.assertEqual(result["delegation_id"], delegation)
        self.assertEqual(
            self.db.authorize(self.agent, "budget.adjust", "budget:2027")["decision"],
            "DENY",
        )

    def test_delegation_denies_amount_over_limit_and_wrong_currency(self):
        self._delegation_contract()
        self.db.grant_delegation(
            "PURCHASE_RECOMMENDATION", target_type="POSITION", target_id=self.position,
            limits={"max_amount": 500, "currency": "PEN"},
            granted_by=self.owner_id, reason="Recomendaciones de compra",
        )
        over = self.db.evaluate_delegated_decision(
            self.agent, "PURCHASE_RECOMMENDATION", "purchase:1", amount=500.01, currency="PEN",
        )
        wrong_currency = self.db.evaluate_delegated_decision(
            self.agent, "PURCHASE_RECOMMENDATION", "purchase:1", amount=100, currency="USD",
        )
        self.assertEqual(over["reason"], "delegated_amount_limit_exceeded")
        self.assertEqual(wrong_currency["reason"], "currency_mismatch")

    def test_delegation_defaults_to_deny_and_owner_reserved_decisions_cannot_be_delegated(self):
        self._delegation_contract()
        denied = self.db.evaluate_delegated_decision(
            self.agent, "HIRE_VENDOR", "vendor:1",
        )
        reserved = self.db.evaluate_delegated_decision(
            self.agent, "CONTRACT_SIGNING", "contract:1",
        )
        self.assertEqual(denied["decision"], "DENY")
        self.assertEqual(reserved["reason"], "owner_reserved_decision")
        with self.assertRaises(ValidationError):
            self.db.grant_delegation(
                "CONTRACT_SIGNING", target_type="AGENT", target_id=self.agent,
                granted_by=self.owner_id, reason="No delegable",
            )

    def test_expired_and_revoked_delegations_are_not_authorized(self):
        self._delegation_contract()
        expired = self.db.grant_delegation(
            "REPORT_APPROVAL", target_type="AGENT", target_id=self.agent,
            effective_from="2000-01-01T00:00:00+00:00",
            effective_until="2000-01-02T00:00:00+00:00",
            granted_by=self.owner_id, reason="Vencida",
        )
        self.assertEqual(
            self.db.evaluate_delegated_decision(
                self.agent, "REPORT_APPROVAL", "report:1",
            )["decision"], "DENY",
        )
        active = self.db.grant_delegation(
            "REPORT_APPROVAL", target_type="AGENT", target_id=self.agent,
            granted_by=self.owner_id, reason="Delegación temporal",
        )
        self.db.set_delegation_status(
            active, "REVOKED", changed_by=self.owner_id, reason="Revocada por el propietario",
        )
        self.assertEqual(
            self.db.evaluate_delegated_decision(
                self.agent, "REPORT_APPROVAL", "report:1",
            )["decision"], "DENY",
        )
        self.assertNotEqual(expired, active)

    def test_delegation_rejects_unsupported_limits_and_ambiguous_matches(self):
        self._delegation_contract()
        with self.assertRaises(ValidationError):
            self.db.grant_delegation(
                "BUDGET_ADJUSTMENT", target_type="AGENT", target_id=self.agent,
                limits={"max_amount": 100}, granted_by=self.owner_id, reason="Invalid",
            )
        self.db.grant_delegation(
            "BUDGET_ADJUSTMENT", target_type="AGENT", target_id=self.agent,
            granted_by=self.owner_id, reason="Agent delegation",
        )
        self.db.grant_delegation(
            "BUDGET_ADJUSTMENT", target_type="POSITION", target_id=self.position,
            granted_by=self.owner_id, reason="Position delegation",
        )
        result = self.db.evaluate_delegated_decision(
            self.agent, "BUDGET_ADJUSTMENT", "budget:1",
        )
        self.assertEqual(result["reason"], "ambiguous_delegations")

    def _active_budget(self, amount=1000):
        budget = self.db.create_budget(
            "OPS-2027", "Presupuesto operativo", "COMPANY", None,
            period_start="2027-01-01", period_end="2027-12-31",
            allocated_amount=amount, currency="PEN", created_by=self.owner_id,
        )
        self.db.activate_budget(budget, activated_by=self.owner_id)
        return budget

    def test_budget_starts_as_draft_and_requires_owner_activation(self):
        budget = self.db.create_budget(
            "DRAFT-01", "Presupuesto borrador", "COMPANY", None,
            period_start="2027-01-01", period_end="2027-12-31",
            allocated_amount=100, currency="PEN", created_by=self.owner_id,
        )
        with self.assertRaises(ValidationError):
            self.db.reserve_budget(
                budget, "REQ-1", "Compra", 10, currency="PEN", reserved_by=self.agent,
            )
        with self.assertRaises(ValidationError):
            self.db.activate_budget(budget, activated_by=self.agent)
        self.db.activate_budget(budget, activated_by=self.owner_id)
        with self.assertRaises(ConflictError):
            self.db.activate_budget(budget, activated_by=self.owner_id)

    def test_budget_reservation_enforces_available_balance_and_currency(self):
        budget = self._active_budget(100)
        self.db.reserve_budget(
            budget, "REQ-100", "Reserva inicial", 70, currency="PEN", reserved_by=self.agent,
        )
        with self.assertRaises(ValidationError):
            self.db.reserve_budget(
                budget, "REQ-200", "Exceso", 31, currency="PEN", reserved_by=self.agent,
            )
        with self.assertRaises(ValidationError):
            self.db.reserve_budget(
                budget, "REQ-300", "Moneda distinta", 10, currency="USD", reserved_by=self.agent,
            )
        summary = self.db.get_budget_summary(budget)
        self.assertEqual(summary["reserved_remaining"], 70)
        self.assertEqual(summary["available"], 30)

    def test_budget_expenses_require_evidence_and_cannot_exceed_reservation(self):
        budget = self._active_budget(200)
        reservation = self.db.reserve_budget(
            budget, "REQ-EXP", "Servicio técnico", 100, currency="PEN", reserved_by=self.agent,
        )
        with self.assertRaises(ValidationError):
            self.db.record_budget_expense(
                reservation, "INV-1", "Factura", 20,
                evidence_ref=" ", recorded_by=self.agent,
            )
        self.db.record_budget_expense(
            reservation, "INV-1", "Factura parcial", 40,
            evidence_ref="evidence://invoice-1", recorded_by=self.agent,
        )
        with self.assertRaises(ValidationError):
            self.db.record_budget_expense(
                reservation, "INV-2", "Exceso", 61,
                evidence_ref="evidence://invoice-2", recorded_by=self.agent,
            )
        summary = self.db.get_budget_summary(budget)
        self.assertEqual(summary["spent"], 40)
        self.assertEqual(summary["reserved_remaining"], 60)
        self.assertEqual(summary["available"], 100)

    def test_budget_reservation_release_returns_unused_capacity(self):
        budget = self._active_budget(100)
        reservation = self.db.reserve_budget(
            budget, "REQ-REL", "Reserva liberable", 80, currency="PEN", reserved_by=self.agent,
        )
        self.db.record_budget_expense(
            reservation, "INV-REL", "Gasto parcial", 30,
            evidence_ref="evidence://invoice-rel", recorded_by=self.agent,
        )
        self.db.release_budget_reservation(
            reservation, released_by=self.owner_id, reason="Solicitud cancelada",
        )
        summary = self.db.get_budget_summary(budget)
        self.assertEqual(summary["spent"], 30)
        self.assertEqual(summary["reserved_remaining"], 0)
        self.assertEqual(summary["available"], 70)

    def test_budget_cannot_close_with_open_reservations(self):
        budget = self._active_budget(100)
        self.db.reserve_budget(
            budget, "REQ-OPEN", "Reserva abierta", 20, currency="PEN", reserved_by=self.agent,
        )
        with self.assertRaises(ConflictError):
            self.db.close_budget(
                budget, closed_by=self.owner_id, reason="Cierre prematuro",
            )
        with self.assertRaises(ValidationError):
            self.db.close_budget(
                budget, closed_by=self.agent, reason="Sin autoridad",
            )

    def test_budget_rejects_invalid_scope_currency_and_amount(self):
        with self.assertRaises(NotFoundError):
            self.db.create_budget(
                "BAD-SCOPE", "Ámbito inexistente", "AGENT", "missing-agent",
                period_start="2027-01-01", period_end="2027-12-31",
                allocated_amount=100, currency="PEN", created_by=self.owner_id,
            )
        with self.assertRaises(ValidationError):
            self.db.create_budget(
                "BAD-CURRENCY", "Moneda distinta", "COMPANY", None,
                period_start="2027-01-01", period_end="2027-12-31",
                allocated_amount=100, currency="USD", created_by=self.owner_id,
            )
        with self.assertRaises(ValidationError):
            self.db.create_budget(
                "BAD-AMOUNT", "Importe inválido", "COMPANY", None,
                period_start="2027-01-01", period_end="2027-12-31",
                allocated_amount=float("inf"), currency="PEN", created_by=self.owner_id,
            )

    def _configure_governed_purchase(self, budget_amount=500):
        self._delegation_contract()
        resource = "purchase:office-equipment"
        self.db.grant_delegation(
            "PURCHASE", target_type="AGENT", target_id=self.agent,
            resource_scope=resource,
            limits={"max_amount": 300, "currency": "PEN"},
            granted_by=self.owner_id, reason="Compra operativa dentro de límites",
        )
        self.db.grant_permission(
            self.agent, self.position, "purchase.create", resource_scope=resource,
            granted_by=self.owner_id,
        )
        budget = self.db.create_budget(
            "PURCHASE-2027", "Compras operativas", "COMPANY", None,
            period_start="2020-01-01", period_end="2099-12-31",
            allocated_amount=budget_amount, currency="PEN", created_by=self.owner_id,
        )
        self.db.activate_budget(budget, activated_by=self.owner_id)
        return resource, budget

    def test_governed_operation_requires_and_accepts_all_three_gates(self):
        resource, budget = self._configure_governed_purchase()
        result = self.db.evaluate_governed_operation(
            self.agent, "PURCHASE", "purchase.create", resource,
            amount=250, currency="PEN", budget_id=budget,
        )
        self.assertEqual(result["decision"], "ALLOW")
        self.assertEqual(result["gates"], {
            "delegation": "ALLOW", "permission": "ALLOW", "budget": "ALLOW",
        })
        self.assertFalse(result["execution_performed"])
        self.assertFalse(result["reservation_created"])
        self.assertTrue(result["owner_authority_retained"])

    def test_governed_operation_denies_when_budget_is_insufficient(self):
        resource, budget = self._configure_governed_purchase(budget_amount=100)
        result = self.db.evaluate_governed_operation(
            self.agent, "PURCHASE", "purchase.create", resource,
            amount=250, currency="PEN", budget_id=budget,
        )
        self.assertEqual(result["decision"], "DENY")
        self.assertEqual(result["gates"]["delegation"], "ALLOW")
        self.assertEqual(result["gates"]["permission"], "ALLOW")
        self.assertEqual(result["budget"]["reason"], "insufficient_budget")

    def test_governed_operation_denies_when_delegation_is_missing(self):
        resource, budget = self._configure_governed_purchase()
        self.db.set_delegation_status(
            self.db.evaluate_delegated_decision(
                self.agent, "PURCHASE", resource, amount=250, currency="PEN",
            )["delegation_id"],
            "REVOKED", changed_by=self.owner_id, reason="Revocada",
        )
        result = self.db.evaluate_governed_operation(
            self.agent, "PURCHASE", "purchase.create", resource,
            amount=250, currency="PEN", budget_id=budget,
        )
        self.assertEqual(result["decision"], "DENY")
        self.assertEqual(result["gates"]["delegation"], "DENY")

    def test_governed_operation_denies_when_permission_is_missing(self):
        resource, budget = self._configure_governed_purchase()
        with self.db._tx() as c:
            c.execute("UPDATE permission_grants SET revoked_at=? WHERE agent_id=?",
                      ("2020-01-01T00:00:00+00:00", self.agent))
        result = self.db.evaluate_governed_operation(
            self.agent, "PURCHASE", "purchase.create", resource,
            amount=250, currency="PEN", budget_id=budget,
        )
        self.assertEqual(result["decision"], "DENY")
        self.assertEqual(result["gates"]["permission"], "DENY")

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
        operation_id = "purchase-submit-123"
        digest = "sha256:payload-v1"
        result = self.db.authorize(self.agent, "finance.commit", "purchase:123",
                                   operation_id=operation_id, payload_digest=digest)
        self.assertEqual(result["decision"], "REQUIRES_APPROVAL")
        approval_id = self.db.request_approval(
            self.agent, "finance.commit", "purchase:123",
            operation_id=operation_id, payload_digest=digest,
        )
        self.db.decide_approval(approval_id, approved=True, decided_by=self.owner_id,
                                note="Autorizado para esta operación")
        allowed = self.db.authorize(self.agent, "finance.commit", "purchase:123",
                                    operation_id=operation_id, payload_digest=digest)
        self.assertEqual(allowed["decision"], "ALLOW")
        self.assertEqual(allowed["approval_id"], approval_id)
        self.db.consume_approval(approval_id, operation_id=operation_id,
                                 payload_digest=digest)
        with self.assertRaises(ConflictError):
            self.db.consume_approval(approval_id, operation_id=operation_id,
                                     payload_digest=digest)
        self.assertEqual(
            self.db.authorize(self.agent, "finance.commit", "purchase:123",
                              operation_id=operation_id, payload_digest=digest)["decision"],
            "REQUIRES_APPROVAL",
        )

    def test_approval_cannot_be_reused_for_changed_payload_or_operation(self):
        self.db.grant_permission(self.agent, self.position, "finance.commit")
        self.db.add_approval_policy("finance.commit")
        approval_id = self.db.request_approval(
            self.agent, "finance.commit", "purchase:123",
            operation_id="op-1", payload_digest="sha256:original",
        )
        self.db.decide_approval(approval_id, approved=True, decided_by=self.owner_id)
        with self.assertRaises(ValidationError):
            self.db.consume_approval(approval_id, operation_id="op-2",
                                     payload_digest="sha256:original")
        with self.assertRaises(ValidationError):
            self.db.consume_approval(approval_id, operation_id="op-1",
                                     payload_digest="sha256:modified")

    def test_approval_cannot_be_consumed_after_grant_revocation(self):
        grant_id = self.db.grant_permission(self.agent, self.position, "finance.commit")
        self.db.add_approval_policy("finance.commit")
        approval_id = self.db.request_approval(
            self.agent, "finance.commit", "purchase:456",
            operation_id="op-revoked", payload_digest="sha256:purchase",
        )
        self.db.decide_approval(approval_id, approved=True, decided_by=self.owner_id)
        self.db.revoke_permission(grant_id)
        with self.assertRaises(ValidationError):
            self.db.consume_approval(approval_id, operation_id="op-revoked",
                                     payload_digest="sha256:purchase")

    def test_organization_structure_returns_nested_units_positions_and_occupants(self):
        root = self.db.create_org_unit("Dirección General")
        finance = self.db.create_org_unit("Finanzas", parent_id=root)
        position = self.db.create_position(
            "CFO-01", "Director Financiero", org_unit_id=finance
        )
        agent = self.db.register_agent("cfo-agent", "Agente CFO")
        self.db.assign_agent(agent, position)
        structure = self.db.get_organization_structure()
        self.assertEqual(len(structure["units"]), 1)
        self.assertEqual(structure["units"][0]["name"], "Dirección General")
        finance_node = structure["units"][0]["children"][0]
        self.assertEqual(finance_node["name"], "Finanzas")
        self.assertEqual(finance_node["positions"][0]["code"], "CFO-01")
        self.assertEqual(finance_node["positions"][0]["occupants"][0]["agent_id"], agent)

    def test_duplicate_root_org_unit_is_rejected(self):
        self.db.create_org_unit("Dirección General")
        with self.assertRaises(ConflictError):
            self.db.create_org_unit("Dirección General")

    def test_agent_contract_is_versioned_and_replaces_previous_active_contract(self):
        first = self.db.create_agent_contract(
            self.agent, self.position, purpose="Administrar control financiero",
            responsibilities=["Preparar reportes", "Detectar desviaciones"],
            objectives=[{"id": "OBJ-1", "target": "reporte mensual"}],
            constraints=["No ejecutar pagos", "No alterar libros contables"],
            metrics=[{"id": "M-1", "name": "reportes entregados", "target": 12}],
        )
        second = self.db.create_agent_contract(
            self.agent, self.position, purpose="Supervisar control financiero",
            responsibilities=["Preparar reportes", "Alertar riesgos"],
            objectives=[{"id": "OBJ-2", "target": "alertas oportunas"}],
            constraints=["No ejecutar pagos"],
            metrics=[{"id": "M-2", "name": "alertas", "target": 100}],
        )
        active = self.db.get_active_agent_contract(self.agent, self.position)
        self.assertEqual(active["id"], second)
        self.assertEqual(active["version"], 2)
        self.assertEqual(active["purpose"], "Supervisar control financiero")
        self.assertNotEqual(first, second)

    def test_ending_assignment_revokes_active_mandate_and_blocks_authorization(self):
        self.db.grant_permission(self.agent, self.position, "finance.report")
        contract = self.db.create_agent_contract(
            self.agent, self.position, purpose="Reportar finanzas",
            responsibilities=["Preparar reportes"], objectives=[], constraints=[],
            metrics=[],
        )
        with closing(self.db._connect()) as conn:
            assignment = conn.execute(
                "SELECT id FROM agent_assignments WHERE agent_id=? AND position_id=? AND ends_at IS NULL",
                (self.agent, self.position),
            ).fetchone()["id"]
        self.db.end_agent_assignment(assignment, reason="Cambio de estructura")
        self.assertEqual(
            self.db.authorize(self.agent, "finance.report", "budget:2026")["decision"],
            "DENY",
        )
        with self.assertRaises(NotFoundError):
            self.db.get_active_agent_contract(self.agent, self.position)
        with self.assertRaises(ConflictError):
            self.db.end_agent_assignment(assignment)
        self.assertTrue(contract)

    def _performance_contract(self):
        return self.db.create_agent_contract(
            self.agent, self.position, purpose="Gestionar entregables",
            responsibilities=["Entregar reportes"], objectives=[],
            constraints=[], metrics=[
                {"id": "M-DELIVERY", "name": "Entregables aceptados", "target": 10}
            ],
        )

    def test_metric_observation_requires_declared_metric_and_active_contract(self):
        contract = self._performance_contract()
        with self.assertRaises(ValidationError):
            self.db.record_metric_observation(
                self.agent, contract, "M-UNKNOWN", "2026-12", 4
            )
        other = self.db.register_agent("other-performance", "Otro agente")
        with self.assertRaises(ValidationError):
            self.db.record_metric_observation(
                other, contract, "M-DELIVERY", "2026-12", 4
            )

    def test_pending_and_rejected_observations_do_not_count_as_verified_results(self):
        contract = self._performance_contract()
        pending = self.db.record_metric_observation(
            self.agent, contract, "M-DELIVERY", "2026-12", 7
        )
        summary = self.db.get_agent_performance_summary(self.agent, contract)
        self.assertEqual(summary["verified_observation_count"], 0)
        self.assertEqual(summary["metrics"][0]["pending_count"], 1)
        self.db.reject_metric_observation(
            pending, rejected_by=self.owner_id, reason="Evidencia insuficiente"
        )
        summary = self.db.get_agent_performance_summary(self.agent, contract)
        self.assertEqual(summary["verified_observation_count"], 0)
        self.assertEqual(summary["metrics"][0]["rejected_count"], 1)

    def test_verified_observation_requires_evidence_and_is_counted(self):
        contract = self._performance_contract()
        observation = self.db.record_metric_observation(
            self.agent, contract, "M-DELIVERY", "2026-12", 8
        )
        with self.assertRaises(ValidationError):
            self.db.verify_metric_observation(
                observation, verified_by=self.owner_id, evidence_ref=" "
            )
        with self.assertRaises(ValidationError):
            self.db.verify_metric_observation(
                observation, verified_by=self.agent,
                evidence_ref="scc://evidence/self-certified",
            )
        self.db.verify_metric_observation(
            observation, verified_by=self.owner_id,
            evidence_ref="scc://evidence/delivery-report-2026-12",
            note="Contrastado con entregables aceptados",
        )
        summary = self.db.get_agent_performance_summary(
            self.agent, contract, period="2026-12"
        )
        self.assertEqual(summary["verified_observation_count"], 1)
        verified = summary["metrics"][0]["verified_observations"][0]
        self.assertEqual(verified["value"], 8)
        self.assertEqual(verified["status"], "VERIFIED")
        with self.assertRaises(ConflictError):
            self.db.verify_metric_observation(
                observation, verified_by=self.owner_id,
                evidence_ref="scc://evidence/again",
            )

    def test_duplicate_metric_observation_for_same_period_is_rejected(self):
        contract = self._performance_contract()
        self.db.record_metric_observation(
            self.agent, contract, "M-DELIVERY", "2026-12", 5
        )
        with self.assertRaises(ConflictError):
            self.db.record_metric_observation(
                self.agent, contract, "M-DELIVERY", "2026-12", 6
            )

    def test_performance_review_freezes_only_verified_evidence(self):
        contract = self._performance_contract()
        pending = self.db.record_metric_observation(
            self.agent, contract, "M-DELIVERY", "2026-12", 9
        )
        verified = self.db.record_metric_observation(
            self.agent, contract, "M-DELIVERY", "2026-11", 7
        )
        self.db.verify_metric_observation(
            verified, verified_by=self.owner_id,
            evidence_ref="scc://evidence/accepted-nov",
        )
        review_id = self.db.create_performance_review(
            self.agent, contract, "2026-12", reviewer_id=self.owner_id,
            findings="Desempeño en revisión; falta evidencia aceptada.",
            strengths=["Entrega regular"], gaps=["Evidencia pendiente"],
            recommendations=["Completar trazabilidad"],
        )
        review = self.db.get_performance_reviews(self.agent, contract_id=contract)[0]
        self.assertEqual(review["id"], review_id)
        self.assertEqual(review["evidence_snapshot"]["verified_observation_count"], 0)
        self.assertEqual(review["evidence_snapshot"]["metrics"], [])
        self.assertEqual(review["recommendations"], ["Completar trazabilidad"])
        self.assertEqual(
            self.db.get_agent_performance_summary(self.agent, contract)["metrics"][0]["pending_count"],
            1,
        )

    def test_performance_review_includes_verified_observations_for_its_period(self):
        contract = self._performance_contract()
        observation = self.db.record_metric_observation(
            self.agent, contract, "M-DELIVERY", "2026-12", 8
        )
        self.db.verify_metric_observation(
            observation, verified_by=self.owner_id,
            evidence_ref="scc://evidence/accepted-dec",
        )
        review_id = self.db.create_performance_review(
            self.agent, contract, "2026-12", reviewer_id=self.owner_id,
            findings="Meta evaluada con evidencia.",
        )
        review = self.db.get_performance_reviews(self.agent, contract_id=contract)[0]
        self.assertEqual(review["id"], review_id)
        snapshot = review["evidence_snapshot"]
        self.assertEqual(snapshot["verified_observation_count"], 1)
        self.assertEqual(snapshot["metrics"][0]["value"], 8)
        self.assertEqual(snapshot["metrics"][0]["evidence_ref"], "scc://evidence/accepted-dec")

    def test_performance_review_rejects_invalid_optional_lists(self):
        contract = self._performance_contract()
        with self.assertRaises(ValidationError):
            self.db.create_performance_review(
                self.agent, contract, "2026-12", reviewer_id=self.owner_id,
                findings="Evaluación", strengths="no es una lista",
            )
        with self.assertRaises(ValidationError):
            self.db.create_performance_review(
                self.agent, contract, "2026-12", reviewer_id=self.owner_id,
                findings="Evaluación", gaps=[" "],
            )

    def test_agent_cannot_review_itself_and_period_review_is_unique(self):
        contract = self._performance_contract()
        with self.assertRaises(ValidationError):
            self.db.create_performance_review(
                self.agent, contract, "2026-12", reviewer_id=self.agent,
                findings="Autoevaluación",
            )
        self.db.create_performance_review(
            self.agent, contract, "2026-12", reviewer_id=self.owner_id,
            findings="Evaluación del propietario",
        )
        with self.assertRaises(ConflictError):
            self.db.create_performance_review(
                self.agent, contract, "2026-12", reviewer_id=self.owner_id,
                findings="Segunda evaluación del mismo periodo",
            )

    def test_agent_contract_requires_active_assignment(self):
        other = self.db.register_agent("unassigned", "Agente sin cargo")
        with self.assertRaises(ValidationError):
            self.db.create_agent_contract(
                other, self.position, purpose="Sin asignación",
                responsibilities=["Ninguna"], objectives=[], constraints=[],
                metrics=[],
            )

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



    def test_objective_hierarchy_and_scope_are_enforced(self):
        strategic = self.db.create_objective(
            "STRATEGIC", "COMPANY", None, "Crecimiento sostenible",
            target_period="2027", responsible_id=self.owner_id,
        )
        commercial = self.db.create_org_unit("Comercial")
        commercial_position = self.db.create_position(
            "COM-01", "Ejecutivo Comercial", org_unit_id=commercial
        )
        self.db.assign_agent(self.agent, commercial_position)
        tactical = self.db.create_objective(
            "TACTICAL", "ORG_UNIT", commercial,
            "Aumentar ventas", target_period="2027-Q1",
            responsible_id=self.owner_id, parent_id=strategic,
        )
        operational = self.db.create_objective(
            "OPERATIONAL", "AGENT", self.agent, "Captar oportunidades",
            target_period="2027-01", responsible_id=self.agent, parent_id=tactical,
        )
        self.assertTrue(strategic and tactical and operational)
        with self.assertRaises(ValidationError):
            self.db.create_objective(
                "STRATEGIC", "COMPANY", None, "Jerarquía inválida",
                target_period="2027", responsible_id=self.owner_id, parent_id=tactical,
            )

    def test_objective_lifecycle_and_assignment_do_not_grant_permissions(self):
        objective = self.db.create_objective(
            "OPERATIONAL", "AGENT", self.agent, "Preparar informe",
            target_period="2027-01", responsible_id=self.agent,
        )
        self.db.set_objective_status(objective, "ACTIVE", changed_by=self.owner_id)
        self.assertEqual(
            self.db.authorize(self.agent, "finance.commit", "payment:1")["decision"],
            "DENY",
        )
        self.db.set_objective_status(objective, "ON_HOLD", changed_by=self.owner_id)
        self.db.set_objective_status(objective, "ACTIVE", changed_by=self.owner_id)
        self.db.set_objective_status(objective, "ACHIEVED", changed_by=self.owner_id)
        with self.assertRaises(ConflictError):
            self.db.set_objective_status(objective, "ACTIVE", changed_by=self.owner_id)

    def test_objective_progress_counts_only_verified_linked_metric_evidence(self):
        contract = self.db.create_agent_contract(
            self.agent, self.position, purpose="Entregar informes",
            responsibilities=["Preparar informes"], objectives=[], constraints=[],
            metrics=[{"id": "M-REPORT", "name": "Informes aceptados"}],
        )
        objective = self.db.create_objective(
            "OPERATIONAL", "AGENT", self.agent, "Entregar informe mensual",
            target_period="2027-01", responsible_id=self.agent,
        )
        self.db.link_objective_metric(
            objective, self.agent, contract, "M-REPORT", created_by=self.owner_id,
        )
        observation = self.db.record_metric_observation(
            self.agent, contract, "M-REPORT", "2027-01", 1,
        )
        self.assertEqual(self.db.get_objective_progress(objective)["verified_evidence_count"], 0)
        self.db.verify_metric_observation(
            observation, verified_by=self.owner_id,
            evidence_ref="scc://evidence/report-2027-01",
        )
        progress = self.db.get_objective_progress(objective, period="2027-01")
        self.assertEqual(progress["verified_evidence_count"], 1)
        self.assertEqual(progress["progress_semantics"], "EVIDENCE_ONLY_NO_AGGREGATE_SCORE")

    def test_objective_rejects_metric_not_declared_in_contract(self):
        contract = self.db.create_agent_contract(
            self.agent, self.position, purpose="Operar",
            responsibilities=["Operar"], objectives=[], constraints=[], metrics=[],
        )
        objective = self.db.create_objective(
            "OPERATIONAL", "AGENT", self.agent, "Objetivo",
            target_period="2027-01", responsible_id=self.agent,
        )
        with self.assertRaises(ValidationError):
            self.db.link_objective_metric(
                objective, self.agent, contract, "M-UNKNOWN", created_by=self.owner_id,
            )


    def test_risk_register_validates_scale_and_tracks_inherent_residual_risk(self):
        objective = self.db.create_objective(
            "STRATEGIC", "COMPANY", None, "Continuidad operativa",
            target_period="2027", responsible_id=self.owner_id,
        )
        risk = self.db.create_risk(
            "Dependencia de proveedor crítico", "TECHNOLOGY", 4, 5,
            owner_ref=self.owner_id, response_strategy="MITIGATE",
            created_by=self.owner_id, objective_id=objective,
        )
        item = self.db.list_risks(objective_id=objective)[0]
        self.assertEqual(item["inherent_score"], 20)
        self.assertIsNone(item["residual_score"])
        with self.assertRaises(ValidationError):
            self.db.create_risk(
                "Escala inválida", "OPERATIONS", 6, 2,
                owner_ref=self.owner_id, response_strategy="ACCEPT",
                created_by=self.owner_id,
            )
        with self.assertRaises(ValidationError):
            self.db.update_risk_assessment(risk, changed_by=self.owner_id, status="CLOSED")
        self.db.update_risk_assessment(
            risk, changed_by=self.owner_id, status="CLOSED",
            residual_likelihood=2, residual_impact=3,
        )
        closed = self.db.list_risks(status="CLOSED")[0]
        self.assertEqual(closed["residual_score"], 6)

    def test_corrective_action_requires_reference_and_evidence_to_complete(self):
        risk = self.db.create_risk(
            "Riesgo operativo", "OPERATIONS", 3, 4,
            owner_ref=self.owner_id, response_strategy="MITIGATE",
            created_by=self.owner_id,
        )
        with self.assertRaises(ValidationError):
            self.db.create_corrective_action(
                "Sin origen", "CORRECTIVE", "OWNER",
                assignee_id=None, created_by=self.owner_id,
            )
        action = self.db.create_corrective_action(
            "Documentar procedimiento alternativo", "PREVENTIVE", "AGENT",
            assignee_id=self.agent, created_by=self.owner_id, risk_id=risk,
        )
        with self.assertRaises(ConflictError):
            self.db.transition_corrective_action(
                action, "IN_PROGRESS", changed_by=self.owner_id,
            )
        self.db.transition_corrective_action(action, "APPROVED", changed_by=self.owner_id)
        self.db.transition_corrective_action(action, "IN_PROGRESS", changed_by=self.owner_id)
        with self.assertRaises(ValidationError):
            self.db.transition_corrective_action(action, "COMPLETED", changed_by=self.owner_id)
        self.db.transition_corrective_action(
            action, "COMPLETED", changed_by=self.owner_id,
            completion_evidence_ref="scc://evidence/procedure-v1",
        )
        result = self.db.list_corrective_actions(status="COMPLETED", risk_id=risk)
        self.assertEqual(result[0]["completion_evidence_ref"], "scc://evidence/procedure-v1")

    def test_risk_and_action_updates_are_audited(self):
        risk = self.db.create_risk(
            "Riesgo de retraso", "DELIVERY", 2, 3,
            owner_ref=self.owner_id, response_strategy="MITIGATE",
            created_by=self.owner_id,
        )
        self.db.update_risk_assessment(
            risk, changed_by=self.owner_id, likelihood=3, impact=4,
        )
        events = self.db.list_audit_events()
        self.assertTrue(any(e["action"] == "risk.assessment_updated" for e in events))

    def test_objective_deviation_lifecycle_requires_resolution_evidence(self):
        objective = self.db.create_objective(
            "OPERATIONAL", "COMPANY", None, "Entregar hito",
            target_period="2027-01", responsible_id=self.owner_id,
        )
        deviation = self.db.record_objective_deviation(
            objective, "2027-01", "DEADLINE_MISSED", "HIGH",
            "Hito no entregado en fecha", owner_ref=self.agent,
            created_by=self.owner_id, cause="Dependencia externa",
            expected_value={"date": "2027-01-15"},
            actual_value={"date": "2027-01-20"},
        )
        self.assertEqual(self.db.list_objective_deviations(objective_id=objective)[0]["status"], "OPEN")
        with self.assertRaises(ValidationError):
            self.db.transition_objective_deviation(
                deviation, "ADDRESSED", changed_by=self.owner_id,
            )
        self.db.transition_objective_deviation(deviation, "UNDER_REVIEW", changed_by=self.owner_id)
        self.db.transition_objective_deviation(
            deviation, "ACTION_PROPOSED", changed_by=self.owner_id,
        )
        self.db.transition_objective_deviation(
            deviation, "ADDRESSED", changed_by=self.owner_id,
            resolution_evidence_ref="scc://evidence/hito-entregado",
        )
        self.db.transition_objective_deviation(
            deviation, "CLOSED", changed_by=self.owner_id,
            resolution_evidence_ref="scc://evidence/aceptacion-hito",
        )
        self.assertEqual(self.db.list_objective_deviations(status="CLOSED")[0]["id"], deviation)

    def test_corrective_action_can_be_linked_to_objective_deviation(self):
        objective = self.db.create_objective(
            "OPERATIONAL", "COMPANY", None, "Reducir fallos",
            target_period="2027-Q1", responsible_id=self.owner_id,
        )
        deviation = self.db.record_objective_deviation(
            objective, "2027-Q1", "QUALITY", "CRITICAL",
            "Tasa de fallos excedida", owner_ref=self.owner_id,
            created_by=self.owner_id,
        )
        action = self.db.create_corrective_action(
            "Investigar causa raíz", "CORRECTIVE", "AGENT",
            assignee_id=self.agent, created_by=self.owner_id,
            deviation_id=deviation,
        )
        linked = self.db.list_corrective_actions(deviation_id=deviation)
        self.assertEqual(linked[0]["id"], action)
        self.assertEqual(linked[0]["objective_id"], objective)

    def test_objective_deviation_validates_risk_objective_scope_and_values(self):
        objective_a = self.db.create_objective(
            "OPERATIONAL", "COMPANY", None, "Objetivo A",
            target_period="2027", responsible_id=self.owner_id,
        )
        objective_b = self.db.create_objective(
            "OPERATIONAL", "COMPANY", None, "Objetivo B",
            target_period="2027", responsible_id=self.owner_id,
        )
        risk = self.db.create_risk(
            "Riesgo B", "OPERATIONS", 2, 3, owner_ref=self.owner_id,
            response_strategy="MITIGATE", created_by=self.owner_id,
            objective_id=objective_b,
        )
        with self.assertRaises(ValidationError):
            self.db.record_objective_deviation(
                objective_a, "2027", "SCOPE", "LOW", "Desviación",
                owner_ref=self.owner_id, created_by=self.owner_id, risk_id=risk,
            )
        with self.assertRaises(ValidationError):
            self.db.record_objective_deviation(
                objective_a, "2027", "SCOPE", "LOW", "Desviación",
                owner_ref=self.owner_id, created_by=self.owner_id,
                expected_value=1,
            )


    def test_executive_escalation_requires_governed_reference_and_owner_decision(self):
        objective = self.db.create_objective(
            "OPERATIONAL", "COMPANY", None, "Aprobar presupuesto",
            target_period="2027-Q1", responsible_id=self.owner_id,
        )
        escalation = self.db.create_executive_escalation(
            "Aprobación de presupuesto", "Supera límite delegado",
            "Autorizar presupuesto adicional", requested_by=self.agent,
            priority="CRITICAL", objective_id=objective,
        )
        self.assertEqual(self.db.list_executive_escalations(status="OPEN")[0]["id"], escalation)
        with self.assertRaises(ValidationError):
            self.db.decide_executive_escalation(
                escalation, "APPROVE", decided_by=self.agent,
                rationale="No autorizado",
            )
        self.db.acknowledge_executive_escalation(escalation, acknowledged_by=self.agent)
        self.db.decide_executive_escalation(
            escalation, "APPROVE", decided_by=self.owner_id,
            rationale="Aprobado dentro del límite revisado",
            decision_evidence_ref="scc://decisions/budget-approval",
        )
        self.assertEqual(self.db.list_executive_escalations(status="DECIDED")[0]["decision"], "APPROVE")

    def test_executive_escalation_cannot_be_decided_twice(self):
        objective = self.db.create_objective(
            "OPERATIONAL", "COMPANY", None, "Objetivo",
            target_period="2027", responsible_id=self.owner_id,
        )
        escalation = self.db.create_executive_escalation(
            "Decisión reservada", "Fuera de mandato",
            "Definir continuidad", requested_by=self.agent,
            objective_id=objective,
        )
        self.db.decide_executive_escalation(
            escalation, "DEFER", decided_by=self.owner_id, rationale="Revisar",
        )
        with self.assertRaises(ConflictError):
            self.db.decide_executive_escalation(
                escalation, "APPROVE", decided_by=self.owner_id, rationale="Cambiar",
            )


    def test_executive_supervision_summary_reports_counts_without_scores(self):
        objective = self.db.create_objective(
            "OPERATIONAL", "COMPANY", None, "Objetivo controlado",
            target_period="2027", responsible_id=self.owner_id,
        )
        self.db.record_objective_deviation(
            objective, "2027", "DELIVERY", "CRITICAL", "Hito crítico incumplido",
            owner_ref=self.agent, created_by=self.owner_id,
        )
        self.db.create_executive_escalation(
            "Decisión pendiente", "Fuera de atribuciones",
            "Resolver continuidad", requested_by=self.agent,
            priority="URGENT", objective_id=objective,
        )
        summary = self.db.get_executive_supervision_summary()
        self.assertEqual(summary["objectives_by_status"]["DRAFT"], 1)
        self.assertEqual(summary["open_deviations_by_severity"]["CRITICAL"], 1)
        self.assertEqual(len(summary["critical_open_deviations"]), 1)
        self.assertEqual(len(summary["pending_owner_decisions"]), 1)
        self.assertNotIn("score", summary)


    def _create_active_work_order_fixture(self):
        self._configure_governed_purchase()
        contract = self.db.get_active_agent_contract(self.agent, self.position)
        objective = self.db.create_objective(
            "OPERATIONAL", "AGENT", self.agent, "Adquirir equipamiento",
            target_period="2027", responsible_id=self.agent, created_by=self.owner_id,
        )
        self.db.set_objective_status(objective, "ACTIVE", changed_by=self.owner_id,
                                     reason="Objetivo aprobado")
        budget = self.db.create_budget(
            "WORK-ORDER-2027", "Presupuesto de orden", "COMPANY", None,
            period_start="2020-01-01", period_end="2099-12-31",
            allocated_amount=500, currency="PEN", created_by=self.owner_id,
        )
        self.db.activate_budget(budget, activated_by=self.owner_id)
        work = self.db.create_work_order(
            objective, self.agent, self.position, contract["id"], budget,
            "Compra de equipamiento", {"items": ["equipo"], "supplier_policy": "approved"},
            ["Factura válida", "Equipo recibido y conforme"], "PURCHASE",
            "purchase.create", "purchase:office-equipment", 250, "PEN",
            "work-order-op-001", "sha256:work-order-payload", created_by=self.owner_id,
        )
        return work

    def test_work_order_requires_active_governance_records(self):
        work = self._create_active_work_order_fixture()
        item = self.db.list_work_orders()[0]
        self.assertEqual(item["id"], work)
        self.assertEqual(item["status"], "PROPOSED")
        self.assertEqual(json.loads(item["acceptance_criteria_json"]),
                         ["Factura válida", "Equipo recibido y conforme"])

    def test_work_order_authorization_is_pre_dispatch_only(self):
        work = self._create_active_work_order_fixture()
        result = self.db.authorize_work_order(work, authorized_by=self.owner_id)
        self.assertTrue(result["authorized"])
        self.assertTrue(result["dispatch_recheck_required"])
        self.assertEqual(self.db.list_work_orders()[0]["status"], "AUTHORIZED")

    def test_work_order_dispatch_requires_matching_operation(self):
        work = self._create_active_work_order_fixture()
        self.db.authorize_work_order(work, authorized_by=self.owner_id)
        with self.assertRaises(ConflictError):
            self.db.record_work_order_dispatch(work, cayu_operation_id="different-operation")
        self.db.record_work_order_dispatch(work, cayu_operation_id="work-order-op-001")
        self.assertEqual(self.db.list_work_orders()[0]["status"], "DISPATCHED")

    def test_executor_cannot_verify_own_work_order(self):
        work = self._create_active_work_order_fixture()
        self.db.authorize_work_order(work, authorized_by=self.owner_id)
        self.db.record_work_order_dispatch(work, cayu_operation_id="work-order-op-001")
        self.db.submit_work_order_result(
            work, agent_id=self.agent, evidence_ref="evidence://receipt-001",
        )
        with self.assertRaises(ValidationError):
            self.db.verify_work_order(
                work, verifier_id=self.agent, accepted=True, note="Autoverificación",
            )

    def test_work_order_requires_independent_verification(self):
        work = self._create_active_work_order_fixture()
        self.db.authorize_work_order(work, authorized_by=self.owner_id)
        self.db.record_work_order_dispatch(work, cayu_operation_id="work-order-op-001")
        self.db.submit_work_order_result(
            work, agent_id=self.agent, evidence_ref="evidence://receipt-001",
        )
        self.db.verify_work_order(
            work, verifier_id=self.owner_id, accepted=True, note="Evidencia revisada",
        )
        self.assertEqual(self.db.list_work_orders()[0]["status"], "VERIFIED")

    def test_work_order_cannot_be_authorized_without_budget_capacity(self):
        work = self._create_active_work_order_fixture()
        budget = self.db.list_work_orders()[0]["budget_id"]
        self.db.reserve_budget(
            budget, "other-commitment", "Compromiso previo", 400,
            currency="PEN", reserved_by=self.owner_id,
        )
        result = self.db.authorize_work_order(work, authorized_by=self.owner_id)
        self.assertFalse(result["authorized"])
        self.assertEqual(result["governance"]["gates"]["budget"], "DENY")


if __name__ == "__main__":
    unittest.main()
