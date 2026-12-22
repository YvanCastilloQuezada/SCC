from __future__ import annotations
import tempfile
import unittest
from pathlib import Path
from scc_core.errors import AuthorizationError
from scc_core.project_access import ProjectAccessStore
from scc_core.store import SQLiteStore

class ProjectAccessStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=Path(self.temp.name)/"scc.sqlite3"
        self.core=SQLiteStore(self.db)
        self.project=self.core.create_project("ACL")
        self.acl=ProjectAccessStore(self.db)
    def tearDown(self): self.temp.cleanup()
    def test_deny_by_default(self):
        self.assertFalse(self.acl.has_access(project_id=self.project.project_id,principal_id="outsider"))
        with self.assertRaises(AuthorizationError):
            self.acl.require_access(project_id=self.project.project_id,principal_id="outsider")
    def test_grant_idempotency_and_role_hierarchy(self):
        self.acl.grant_access(project_id=self.project.project_id,principal_id="owner",role="OWNER",granted_by="owner")
        grant=self.acl.grant_access(project_id=self.project.project_id,principal_id="viewer",role="VIEWER",granted_by="owner")
        self.assertEqual(grant,self.acl.grant_access(project_id=self.project.project_id,principal_id="viewer",role="VIEWER",granted_by="owner"))
        self.assertTrue(self.acl.has_access(project_id=self.project.project_id,principal_id="viewer"))
        self.assertFalse(self.acl.has_access(project_id=self.project.project_id,principal_id="viewer",minimum_role="EDITOR"))
    def test_revocation(self):
        self.acl.grant_access(project_id=self.project.project_id,principal_id="viewer",role="VIEWER",granted_by="owner")
        self.acl.revoke_access(project_id=self.project.project_id,principal_id="viewer",revoked_by="owner")
        self.assertFalse(self.acl.has_access(project_id=self.project.project_id,principal_id="viewer"))
    def test_project_isolation(self):
        other=self.core.create_project("Other")
        self.acl.grant_access(project_id=self.project.project_id,principal_id="user",role="VIEWER",granted_by="owner")
        self.assertFalse(self.acl.has_access(project_id=other.project_id,principal_id="user"))

if __name__=="__main__": unittest.main()
