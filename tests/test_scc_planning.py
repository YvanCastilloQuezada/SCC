from __future__ import annotations

import unittest

from scc_core.errors import ValidationError
from scc_core.planning import DependencyPlanner, PlannedTask


class DependencyPlannerTests(unittest.TestCase):
    def test_builds_deterministic_parallel_execution_waves(self):
        tasks = [
            PlannedTask("foundation", priority=80),
            PlannedTask("api", depends_on=("foundation",), priority=70),
            PlannedTask("memory", depends_on=("foundation",), priority=90),
            PlannedTask("integration", depends_on=("api", "memory"), priority=100),
        ]
        plan = DependencyPlanner.build(tasks)
        self.assertEqual(
            plan.waves,
            (("foundation",), ("memory", "api"), ("integration",)),
        )
        self.assertEqual(
            plan.ordered_task_ids,
            ("foundation", "memory", "api", "integration"),
        )
        self.assertEqual(plan.dependency_count, 4)

    def test_rejects_missing_dependencies(self):
        with self.assertRaisesRegex(ValidationError, "missing dependencies"):
            DependencyPlanner.build([
                PlannedTask("api", depends_on=("database",)),
            ])

    def test_rejects_dependency_cycles(self):
        with self.assertRaisesRegex(ValidationError, "cycle detected"):
            DependencyPlanner.build([
                PlannedTask("a", depends_on=("b",)),
                PlannedTask("b", depends_on=("a",)),
            ])

    def test_rejects_self_dependency_and_duplicate_ids(self):
        with self.assertRaisesRegex(ValidationError, "depend on itself"):
            DependencyPlanner.build([PlannedTask("a", depends_on=("a",))])
        with self.assertRaisesRegex(ValidationError, "Duplicate task_id"):
            DependencyPlanner.build([PlannedTask("a"), PlannedTask("a")])

    def test_ready_tasks_require_all_dependencies_completed(self):
        tasks = [
            PlannedTask("base"),
            PlannedTask("api", depends_on=("base",), priority=80),
            PlannedTask("docs", depends_on=("base",), priority=50),
            PlannedTask("release", depends_on=("api", "docs")),
        ]
        self.assertEqual(
            DependencyPlanner.ready_tasks(tasks, set()),
            ("base",),
        )
        self.assertEqual(
            DependencyPlanner.ready_tasks(tasks, {"base"}),
            ("api", "docs"),
        )
        self.assertEqual(
            DependencyPlanner.ready_tasks(tasks, {"base", "api", "docs"}),
            ("release",),
        )

    def test_rejects_unknown_completed_ids_and_invalid_priority(self):
        with self.assertRaisesRegex(ValidationError, "not part of this plan"):
            DependencyPlanner.ready_tasks([PlannedTask("a")], {"external"})
        with self.assertRaisesRegex(ValidationError, "Invalid priority"):
            DependencyPlanner.build([PlannedTask("a", priority=101)])


if __name__ == "__main__":
    unittest.main()
