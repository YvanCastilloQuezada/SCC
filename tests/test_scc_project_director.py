from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import NotFoundError, ValidationError
from scc_core.planning import PlannedTask
from scc_core.project_director import ProjectDirectorStore
from scc_core.store import SQLiteStore


class ProjectDirectorPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("SCC Director test")
        self.task_a = self.core.create_task(self.project.project_id, "Foundation", priority=90)
        self.task_b = self.core.create_task(self.project.project_id, "API", priority=80)
        self.director = ProjectDirectorStore(self.database)
        self.objective = self.director.create_objective(
            self.project.project_id, "Deliver persistent planning"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_objective_and_plan_survive_new_store_instances(self):
        plan = self.director.create_plan_revision(
            self.objective.objective_id,
            [
                PlannedTask(self.task_a.task_id, priority=90),
                PlannedTask(self.task_b.task_id, depends_on=(self.task_a.task_id,), priority=80),
            ],
        )
        published = self.director.publish_plan_revision(plan.plan_id)

        reopened = ProjectDirectorStore(self.database)
        self.assertEqual(reopened.get_objective(self.objective.objective_id), self.objective)
        restored = reopened.get_plan_revision(plan.plan_id)
        self.assertEqual(restored, published)
        self.assertEqual(
            reopened.get_plan_tasks(plan.plan_id),
            (
                PlannedTask(self.task_a.task_id, priority=90),
                PlannedTask(self.task_b.task_id, depends_on=(self.task_a.task_id,), priority=80),
            ),
        )

    def test_plan_tasks_restore_persisted_topological_order_not_task_id_order(self):
        plan = self.director.create_plan_revision(
            self.objective.objective_id,
            [
                PlannedTask(self.task_a.task_id, priority=90),
                PlannedTask(self.task_b.task_id, depends_on=(self.task_a.task_id,), priority=80),
            ],
        )
        restored = ProjectDirectorStore(self.database).get_plan_tasks(plan.plan_id)
        self.assertEqual(
            restored,
            (
                PlannedTask(self.task_a.task_id, priority=90),
                PlannedTask(self.task_b.task_id, depends_on=(self.task_a.task_id,), priority=80),
            ),
        )

    def test_plan_revision_numbers_increase_without_overwriting_history(self):
        first = self.director.create_plan_revision(
            self.objective.objective_id, [PlannedTask(self.task_a.task_id)]
        )
        self.director.publish_plan_revision(first.plan_id)
        second = self.director.create_plan_revision(
            self.objective.objective_id,
            [PlannedTask(self.task_a.task_id), PlannedTask(self.task_b.task_id)],
        )
        self.assertEqual(first.revision, 1)
        self.assertEqual(second.revision, 2)
        self.assertEqual(self.director.get_plan_revision(first.plan_id).status, "PUBLISHED")

    def test_published_revision_and_children_are_immutable(self):
        plan = self.director.create_plan_revision(
            self.objective.objective_id,
            [PlannedTask(self.task_a.task_id), PlannedTask(
                self.task_b.task_id, depends_on=(self.task_a.task_id,)
            )],
        )
        self.director.publish_plan_revision(plan.plan_id)
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                conn.execute(
                    "UPDATE plan_revisions SET status='DRAFT' WHERE plan_id=?",
                    (plan.plan_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                conn.execute(
                    "DELETE FROM plan_tasks WHERE plan_id=? AND task_id=?",
                    (plan.plan_id, self.task_a.task_id),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                conn.execute(
                    "INSERT INTO plan_tasks(plan_id,task_id,priority) VALUES(?,?,?)",
                    (plan.plan_id, self.task_a.task_id, 10),
                )

    def test_rejects_tasks_from_another_project(self):
        other_project = self.core.create_project("Other project")
        foreign_task = self.core.create_task(other_project.project_id, "Foreign task")
        with self.assertRaisesRegex(ValidationError, "objective project"):
            self.director.create_plan_revision(
                self.objective.objective_id,
                [PlannedTask(self.task_a.task_id), PlannedTask(foreign_task.task_id)],
            )

    def test_rejects_unknown_task_and_rolls_back_revision(self):
        with self.assertRaises(NotFoundError):
            self.director.create_plan_revision(
                self.objective.objective_id,
                [PlannedTask("tsk_does_not_exist")],
            )
        plan = self.director.create_plan_revision(
            self.objective.objective_id, [PlannedTask(self.task_a.task_id)]
        )
        self.assertEqual(plan.revision, 1)

    def test_rejects_cycles_before_persisting(self):
        with self.assertRaisesRegex(ValidationError, "cycle detected"):
            self.director.create_plan_revision(
                self.objective.objective_id,
                [
                    PlannedTask(self.task_a.task_id, depends_on=(self.task_b.task_id,)),
                    PlannedTask(self.task_b.task_id, depends_on=(self.task_a.task_id,)),
                ],
            )
        plan = self.director.create_plan_revision(
            self.objective.objective_id, [PlannedTask(self.task_a.task_id)]
        )
        self.assertEqual(plan.revision, 1)

    def test_publish_is_idempotent(self):
        plan = self.director.create_plan_revision(
            self.objective.objective_id, [PlannedTask(self.task_a.task_id)]
        )
        first = self.director.publish_plan_revision(plan.plan_id)
        second = self.director.publish_plan_revision(plan.plan_id)
        self.assertEqual(first, second)

    def test_rejects_empty_plan_and_unknown_objective(self):
        with self.assertRaisesRegex(ValidationError, "at least one task"):
            self.director.create_plan_revision(self.objective.objective_id, [])
        with self.assertRaises(NotFoundError):
            self.director.create_plan_revision("obj_unknown", [PlannedTask(self.task_a.task_id)])

    def _baseline_content(self, lifecycle_stage_id=None):
        content = {
            "route": "A",
            "stage_id": "A5",
            "goal": "Deliver a governed project baseline",
            "requirements": ["R1"],
            "constraints": ["C1"],
            "assumptions": ["A1"],
            "unknowns": ["U1"],
            "risks": ["risk-1"],
            "dependencies": ["dep-1"],
            "scope": {"included": ["feature"]},
            "agent_role_requirements": ["architect"],
            "accepted_memory_candidate_ids": [],
            "prompt_work_package_candidate_id": "prompt-candidate-1",
            "prompt_work_package_source_id": "source-1",
            "prompt_work_package_ref": "prompt:work-package-1",
            "prompt_work_package_digest": "sha256:" + "a" * 64,
            "acceptance_criteria": ["criterion-1"],
            "budget": {"limit": 100},
        }
        if lifecycle_stage_id is not None:
            content["lifecycle_stage_id"] = lifecycle_stage_id
        return content

    def test_baseline_accepts_canonical_lifecycle_stage_id_without_replacing_route_stage(self):
        baseline = self.director.create_baseline_revision(
            project_id=self.project.project_id,
            content=self._baseline_content("PLANIFICACION"),
            created_by="project-owner",
        )
        self.assertEqual(baseline.content["stage_id"], "A5")
        self.assertEqual(baseline.content["lifecycle_stage_id"], "PLANIFICACION")

    def test_baseline_rejects_unknown_canonical_lifecycle_stage_id(self):
        with self.assertRaisesRegex(ValidationError, "nine canonical lifecycle stage IDs"):
            self.director.create_baseline_revision(
                project_id=self.project.project_id,
                content=self._baseline_content("ROUTE_A_STAGE_5"),
                created_by="project-owner",
            )


if __name__ == "__main__":
    unittest.main()
