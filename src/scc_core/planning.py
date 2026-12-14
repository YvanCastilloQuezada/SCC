"""Deterministic project planning primitives owned by SCC.

This module validates dependency graphs and computes execution waves. It does
not execute tasks, infer completion, or grant permissions. Those remain the
responsibility of SCC's service and governance layers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .errors import ValidationError


@dataclass(frozen=True, slots=True)
class PlannedTask:
    task_id: str
    depends_on: tuple[str, ...] = ()
    priority: int = 50


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    ordered_task_ids: tuple[str, ...]
    waves: tuple[tuple[str, ...], ...]
    dependency_count: int


class DependencyPlanner:
    """Validate and schedule a finite task DAG deterministically."""

    @staticmethod
    def build(tasks: Iterable[PlannedTask]) -> ExecutionPlan:
        task_list = tuple(tasks)
        by_id: dict[str, PlannedTask] = {}
        for task in task_list:
            if not task.task_id or not task.task_id.strip():
                raise ValidationError("task_id cannot be empty")
            if task.task_id in by_id:
                raise ValidationError(f"Duplicate task_id: {task.task_id}")
            if not 0 <= task.priority <= 100:
                raise ValidationError(f"Invalid priority for task {task.task_id}")
            by_id[task.task_id] = task

        for task in task_list:
            if task.task_id in task.depends_on:
                raise ValidationError(f"Task cannot depend on itself: {task.task_id}")
            if len(set(task.depends_on)) != len(task.depends_on):
                raise ValidationError(f"Duplicate dependency in task: {task.task_id}")
            missing = sorted(set(task.depends_on) - by_id.keys())
            if missing:
                raise ValidationError(
                    f"Task {task.task_id} references missing dependencies: {', '.join(missing)}"
                )

        remaining = {task_id: set(task.depends_on) for task_id, task in by_id.items()}
        dependents: dict[str, set[str]] = {task_id: set() for task_id in by_id}
        for task_id, dependencies in remaining.items():
            for dependency in dependencies:
                dependents[dependency].add(task_id)

        waves: list[tuple[str, ...]] = []
        ordered: list[str] = []
        while remaining:
            ready = [
                task_id for task_id, dependencies in remaining.items()
                if not dependencies
            ]
            if not ready:
                cycle_nodes = sorted(remaining)
                raise ValidationError(
                    "Dependency cycle detected among unresolved tasks: "
                    + ", ".join(cycle_nodes)
                )
            ready.sort(key=lambda task_id: (-by_id[task_id].priority, task_id))
            wave = tuple(ready)
            waves.append(wave)
            ordered.extend(wave)
            for completed_id in wave:
                remaining.pop(completed_id)
            for dependencies in remaining.values():
                dependencies.difference_update(wave)

        edge_count = sum(len(task.depends_on) for task in task_list)
        return ExecutionPlan(tuple(ordered), tuple(waves), edge_count)

    @staticmethod
    def ready_tasks(
        tasks: Iterable[PlannedTask],
        completed_task_ids: set[str],
    ) -> tuple[str, ...]:
        task_list = tuple(tasks)
        known_ids = {task.task_id for task in task_list}
        unknown_completed = completed_task_ids - known_ids
        if unknown_completed:
            raise ValidationError(
                "Completed task IDs are not part of this plan: "
                + ", ".join(sorted(unknown_completed))
            )
        DependencyPlanner.build(task_list)
        ready = [
            task for task in task_list
            if task.task_id not in completed_task_ids
            and set(task.depends_on).issubset(completed_task_ids)
        ]
        ready.sort(key=lambda task: (-task.priority, task.task_id))
        return tuple(task.task_id for task in ready)
