from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from scc_core.copilot import CopilotToolCall, ModelTurn, SCCCopilot
from scc_core.quality_director import QualityDirectorStore
from scc_core.store import SQLiteStore


class FakeModel:
    def __init__(self):
        self.turns = [
            ModelTurn(tool_calls=(CopilotToolCall(
                "qcid-1", "scc.qcid_assess_gate",
                {"project_id": "p-placeholder", "gate": "RELEASE"},
            ),)),
            ModelTurn(content="La evidencia de calidad requiere revisión."),
        ]

    def complete(self, *, messages, tools):
        return self.turns.pop(0)


class QCIDCopilotIntegrationTests(unittest.TestCase):
    def test_unbound_copilot_cannot_read_project_qcid_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "scc.sqlite3"
            core = SQLiteStore(database)
            service = Mock()
            service.store = core
            copilot = SCCCopilot(
                service=service, model=FakeModel(),
                quality_director_store=QualityDirectorStore(database),
            )
            names = {item["name"] for item in copilot._tool_specs()}
            self.assertNotIn("scc.qcid_assess_gate", names)
            result = copilot._run_tool(
                CopilotToolCall(
                    "unbound-qcid", "scc.qcid_assess_gate",
                    {"project_id": "any-project", "gate": "RELEASE"},
                )
            )
            self.assertEqual(result["error"], "project_scope_required")

    def test_project_scoped_copilot_rejects_cross_project_qcid_request(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "scc.sqlite3"
            core = SQLiteStore(database)
            project_a = core.create_project("Project A")
            project_b = core.create_project("Project B")
            service = Mock()
            service.store = core
            copilot = SCCCopilot(
                service=service, model=FakeModel(),
                quality_director_store=QualityDirectorStore(database),
            )
            result = copilot._run_tool(
                CopilotToolCall(
                    "cross-project-qcid", "scc.qcid_assess_gate",
                    {"project_id": project_b.project_id, "gate": "RELEASE"},
                ),
                project_id=project_a.project_id,
            )
            self.assertEqual(result["error"], "project_scope_mismatch")

    def test_project_scoped_copilot_can_read_qcid_gate_without_authority(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "scc.sqlite3"
            core = SQLiteStore(database)
            project = core.create_project("QCID Copilot integration")
            quality = QualityDirectorStore(database)
            quality.record_assessment(
                project_id=project.project_id,
                lifecycle_stage="TESTING",
                artifact_ref="commit:123",
                evidence={"tests": {"passed": 3}},
                assessor_id="builder",
            )
            service = Mock()
            service.store = core
            model = FakeModel()
            model.turns[0] = ModelTurn(tool_calls=(CopilotToolCall(
                "qcid-1", "scc.qcid_assess_gate",
                {"project_id": project.project_id, "gate": "RELEASE"},
            ),))
            copilot = SCCCopilot(
                service=service, model=model,
                quality_director_store=quality,
            )
            specs = {item["name"] for item in copilot._tool_specs(project.project_id)}
            self.assertIn("scc.qcid_assess_gate", specs)
            response = copilot.respond(
                "Consulta la recomendación QCID", project_id=project.project_id
            )
            self.assertEqual(response.tool_results[0]["result"]["status"], "REVIEW_REQUIRED")
            self.assertIn("revisión", response.content)

    def test_project_scoped_copilot_reads_qcid_by_canonical_lifecycle_stage_id(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "scc.sqlite3"
            core = SQLiteStore(database)
            project = core.create_project("Canonical lifecycle QCID")
            quality = QualityDirectorStore(database)
            assessment = quality.record_assessment(
                project_id=project.project_id,
                lifecycle_stage="legacy-label",
                lifecycle_stage_id="DEFINICION",
                artifact_ref="commit:canonical",
                evidence={"checks": ["unit", "integration"]},
                assessor_id="builder",
            )
            quality.record_independent_verification(
                assessment_id=assessment.assessment_id,
                verifier_id="reviewer",
                artifact_digest=assessment.artifact_digest,
                result="PASS",
                rationale="Verified canonical stage evidence",
            )
            service = Mock()
            service.store = core
            model = FakeModel()
            model.turns[0] = ModelTurn(tool_calls=(CopilotToolCall(
                "qcid-canonical", "scc.qcid_assess_gate",
                {"project_id": project.project_id, "gate": "DEFINICION"},
            ),))
            copilot = SCCCopilot(
                service=service, model=model,
                quality_director_store=quality,
            )
            response = copilot.respond(
                "Consulta QCID en la etapa de definición",
                project_id=project.project_id,
            )
            self.assertEqual(
                response.tool_results[0]["result"]["status"], "QUALITY_EVIDENCE_PASS"
            )
            self.assertEqual(
                response.tool_results[0]["result"]["gate"], "DEFINICION"
            )


if __name__ == "__main__":
    unittest.main()
