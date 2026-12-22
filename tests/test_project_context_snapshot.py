from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scc_core.errors import AuthorizationError, NotFoundError, ValidationError
from scc_core.planning import PlannedTask
from scc_core.project_access import ProjectAccessStore
from scc_core.project_context_snapshot import (
    ProjectContextSnapshotBuilder,
    verify_snapshot_digest,
)
from scc_core.project_director import ProjectDirectorStore
from scc_core.project_memory_candidates import ProjectMemoryCandidateStore
from scc_core.project_memory import ProjectMemoryStore
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectContextSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Snapshot project")
        self.task = self.core.create_task(self.project.project_id, "Evaluate opportunity")
        self.other_project = self.core.create_project("Other project")
        self.other_task = self.core.create_task(self.other_project.project_id, "Foreign task")
        self.access = ProjectAccessStore(self.database)
        self.access.grant_access(
            project_id=self.project.project_id,
            principal_id="owner",
            role="OWNER",
            granted_by="owner",
        )
        self.access.grant_access(
            project_id=self.other_project.project_id,
            principal_id="other-owner",
            role="OWNER",
            granted_by="other-owner",
        )
        self.director = ProjectDirectorStore(self.database)
        self.objective = self.director.create_objective(
            self.project.project_id, "Deliver an evaluated opportunity"
        )
        self.plan = self.director.create_plan_revision(
            self.objective.objective_id, [PlannedTask(self.task.task_id)]
        )
        self.plan = self.director.publish_plan_revision(self.plan.plan_id)
        self.other_objective = self.director.create_objective(
            self.other_project.project_id, "Other objective"
        )
        self.other_plan = self.director.create_plan_revision(
            self.other_objective.objective_id, [PlannedTask(self.other_task.task_id)]
        )
        self.other_plan = self.director.publish_plan_revision(self.other_plan.plan_id)

        self.memory_store = ProjectMemoryStore(self.database)
        self.sources = ProjectMemorySourceStore(self.database)
        self.candidates = ProjectMemoryCandidateStore(self.database)
        self.fact_source = self.sources.register_source(
            project_id=self.project.project_id,
            source_type="DOCUMENT",
            source_ref="docs/approved-brief.md",
            title="Approved project brief",
            content_digest="a" * 64,
            media_type="text/markdown",
        )
        self.prompt_source = self.sources.register_source(
            project_id=self.project.project_id,
            source_type="DOCUMENT",
            source_ref="prompts/opportunity-evaluation-v1.md",
            title="Opportunity evaluation prompt package",
            content_digest="b" * 64,
            media_type="text/markdown",
        )
        self.fact_candidate = self.candidates.propose(
            project_id=self.project.project_id,
            source_id=self.fact_source.source_id,
            category="FACT",
            content="El proyecto debe priorizar accesibilidad y trazabilidad.",
        )
        self.fact_memory = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=self.fact_candidate.candidate_id,
            review_note="Contrastado con el brief aprobado.",
        )
        self.prompt_candidate = self.candidates.propose(
            project_id=self.project.project_id,
            source_id=self.prompt_source.source_id,
            category="DECISION",
            content="Prompt package: evaluate an opportunity with evidence and no external side effects.",
        )
        self.prompt_memory = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=self.prompt_candidate.candidate_id,
            review_note="Prompt package reviewed and accepted.",
        )
        deadline = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        baseline_content = {
            "route": "A",
            "stage_id": "opportunity-assessment",
            "goal": "Assess one opportunity and return an evidence-backed dossier.",
            "requirements": ["Evidence-backed assessment", "No external side effects"],
            "constraints": ["SCC retains acceptance authority"],
            "assumptions": [],
            "unknowns": [],
            "risks": ["Incomplete source evidence"],
            "dependencies": ["Approved project brief"],
            "scope": {
                "included_paths": ["opportunity"],
                "excluded_paths": ["funding", "external-publication"],
                "side_effects": [],
                "stop_conditions": ["Missing source evidence"],
            },
            "agent_role_requirements": ["strategic", "technical", "financial", "red_team", "integrator"],
            "accepted_memory_candidate_ids": [self.fact_candidate.candidate_id],
            "prompt_work_package_candidate_id": self.prompt_candidate.candidate_id,
            "prompt_work_package_source_id": self.prompt_source.source_id,
            "prompt_work_package_ref": self.prompt_source.source_ref,
            "prompt_work_package_digest": self.prompt_source.content_digest,
            "acceptance_criteria": ["SCC evidence verification succeeds", "Human decision remains required"],
            "required_evidence": ["dossier artifact", "measured usage"],
            "review_roles": ["project-owner"],
            "budget": {
                "max_tokens": 100000,
                "max_cost_microunits": 1000000,
                "deadline": deadline,
            },
            "policy_version": "test-policy-v1",
        }
        self.baseline = self.director.create_baseline_revision(
            project_id=self.project.project_id,
            content=baseline_content,
            created_by="owner",
        )
        self.approved_baseline = self.director.approve_baseline_revision(
            project_id=self.project.project_id,
            baseline_id=self.baseline.baseline_id,
            approved_by="owner",
        )
        self.builder = ProjectContextSnapshotBuilder(str(self.database))

    def tearDown(self):
        self.temp.cleanup()

    def build(self, **overrides):
        args = {
            "project_id": self.project.project_id,
            "objective_id": self.objective.objective_id,
            "plan_id": self.plan.plan_id,
            "task_id": self.task.task_id,
            "principal_id": "owner",
            "action": "opportunity.evaluate",
            "idempotency_key": "idem-snapshot-test-01",
            "baseline_id": self.baseline.baseline_id,
            "request_id": "request-001",
            "idea": "Evaluate the proposed opportunity.",
        }
        args.update(overrides)
        return self.builder.build(**args)

    def test_builds_digest_bound_snapshot_from_approved_records(self):
        snapshot = self.build()
        self.assertTrue(verify_snapshot_digest(snapshot))
        self.assertEqual(snapshot["contract_version"], "1.0")
        self.assertEqual(snapshot["project"]["baseline_id"], self.baseline.baseline_id)
        self.assertEqual(snapshot["project"]["plan_id"], self.plan.plan_id)
        self.assertEqual(snapshot["request"]["principal_id"], "owner")
        self.assertEqual(
            snapshot["request"]["baseline_approval_ref"],
            self.approved_baseline.approval_ref,
        )
        self.assertEqual(
            {item["kind"] for item in snapshot["context_items"]},
            {"fact", "prompt_work_package"},
        )
        self.assertTrue(all(item["validation_status"] == "ACCEPTED"
                            for item in snapshot["context_items"]))

    def test_rejects_unapproved_baseline(self):
        draft = self.director.create_baseline_revision(
            project_id=self.project.project_id,
            content=self.baseline.content,
            created_by="owner",
        )
        with self.assertRaises(NotFoundError):
            self.build(baseline_id=draft.baseline_id)

    def test_rejects_plan_from_another_project(self):
        with self.assertRaises(ValidationError):
            self.build(
                project_id=self.project.project_id,
                objective_id=self.objective.objective_id,
                plan_id=self.other_plan.plan_id,
                task_id=self.task.task_id,
                principal_id="owner",
                baseline_id=self.baseline.baseline_id,
            )

    def test_rejects_non_member_even_when_project_ids_are_known(self):
        with self.assertRaises(AuthorizationError):
            self.build(principal_id="outsider")

    def test_rejects_prompt_package_if_not_accepted(self):
        pending = self.candidates.propose(
            project_id=self.project.project_id,
            source_id=self.prompt_source.source_id,
            category="DECISION",
            content="A pending prompt package that is not approved.",
        )
        revised = dict(self.baseline.content)
        revised["prompt_work_package_candidate_id"] = pending.candidate_id
        draft = self.director.create_baseline_revision(
            project_id=self.project.project_id,
            content=revised,
            created_by="owner",
        )
        self.director.approve_baseline_revision(
            project_id=self.project.project_id,
            baseline_id=draft.baseline_id,
            approved_by="owner",
        )
        with self.assertRaises(AuthorizationError):
            self.build(baseline_id=draft.baseline_id)

    def test_rejects_expired_baseline_budget(self):
        revised = dict(self.baseline.content)
        revised["budget"] = {
            **revised["budget"],
            "deadline": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
        }
        draft = self.director.create_baseline_revision(
            project_id=self.project.project_id,
            content=revised,
            created_by="owner",
        )
        self.director.approve_baseline_revision(
            project_id=self.project.project_id,
            baseline_id=draft.baseline_id,
            approved_by="owner",
        )
        with self.assertRaises(ValidationError):
            self.build(baseline_id=draft.baseline_id)


if __name__ == "__main__":
    unittest.main()
