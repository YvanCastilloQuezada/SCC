from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ConflictError, NotFoundError, ValidationError
from scc_core.project_context_snapshot import snapshot_digest
from scc_core.project_context_snapshot_store import ProjectContextSnapshotStore


class ProjectContextSnapshotStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.store = ProjectContextSnapshotStore(self.database)
        self.snapshot = {
            "contract": "scc.project_context_snapshot",
            "contract_version": "1.0",
            "snapshot_id": "pcs-test-001",
            "created_at": "2026-12-22T00:00:00+00:00",
            "expires_at": "2026-12-22T00:15:00+00:00",
            "project": {"project_id": "project-1"},
            "request": {"principal_id": "owner", "idempotency_key": "request-1"},
            "context_items": [],
        }
        self.snapshot["snapshot_digest"] = snapshot_digest(self.snapshot)

    def tearDown(self):
        self.temp.cleanup()

    def test_save_and_read_back_exact_snapshot(self):
        saved = self.store.save(self.snapshot)
        loaded = self.store.get(
            snapshot_id="pcs-test-001", project_id="project-1", principal_id="owner"
        )
        self.assertEqual(saved, self.snapshot)
        self.assertEqual(loaded, self.snapshot)

    def test_save_is_idempotent_for_exact_same_snapshot(self):
        first = self.store.save(self.snapshot)
        second = self.store.save(self.snapshot)
        self.assertEqual(first, second)

    def test_rejects_reuse_of_idempotency_key_with_different_content(self):
        self.store.save(self.snapshot)
        changed = dict(self.snapshot)
        changed["goal"] = {"idea": "different request"}
        changed["snapshot_digest"] = snapshot_digest(changed)
        with self.assertRaises(ConflictError):
            self.store.save(changed)

    def test_rejects_reuse_of_idempotency_key_by_another_principal(self):
        self.store.save(self.snapshot)
        changed = dict(self.snapshot)
        changed["snapshot_id"] = "pcs-another-principal"
        changed["request"] = {
            **self.snapshot["request"], "principal_id": "other-owner"
        }
        changed["snapshot_digest"] = snapshot_digest(changed)
        with self.assertRaises(ConflictError):
            self.store.save(changed)

    def test_rejects_invalid_digest(self):
        changed = dict(self.snapshot)
        changed["snapshot_digest"] = "sha256:invalid"
        with self.assertRaises(ValidationError):
            self.store.save(changed)

    def test_readback_is_scoped_to_project_and_principal(self):
        self.store.save(self.snapshot)
        with self.assertRaises(NotFoundError):
            self.store.get(
                snapshot_id="pcs-test-001", project_id="another-project",
                principal_id="owner",
            )
        with self.assertRaises(NotFoundError):
            self.store.get(
                snapshot_id="pcs-test-001", project_id="project-1",
                principal_id="another-principal",
            )


    def test_project_scoped_read_allows_distinct_authorized_reviewer(self):
        self.store.save(self.snapshot)
        reviewed = self.store.get_for_project(
            snapshot_id="pcs-test-001", project_id="project-1"
        )
        self.assertEqual(reviewed, self.snapshot)

    def test_project_scoped_read_rejects_another_project(self):
        self.store.save(self.snapshot)
        with self.assertRaises(NotFoundError):
            self.store.get_for_project(
                snapshot_id="pcs-test-001", project_id="another-project"
            )


if __name__ == "__main__":
    unittest.main()
