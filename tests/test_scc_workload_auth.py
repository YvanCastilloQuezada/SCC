from __future__ import annotations
import tempfile, unittest
from pathlib import Path
from scc_core.errors import AuthorizationError
from scc_core.workload_auth import WorkloadTokenVerifier, issue_workload_token

class WorkloadTokenVerifierTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=Path(self.tmp.name)/"scc.sqlite3"
        self.secret="test-secret-material-with-at-least-32-bytes"
        self.cfg={"cayu-key":{"secret":self.secret,"issuer":"scc-workloads","principal_id":"cayu-worker","motor_id":"motor-cayu","permissions":["execution:worker"]}}
        self.verifier=WorkloadTokenVerifier(self.db,self.cfg)
    def tearDown(self): self.tmp.cleanup()
    def token(self,**kw):
        args={"key_id":"cayu-key","secret":self.secret,"issuer":"scc-workloads","principal_id":"cayu-worker","motor_id":"motor-cayu"}
        args.update(kw); return issue_workload_token(**args)
    def test_valid_token_uses_server_side_identity(self):
        p=self.verifier.resolve({"HTTP_X_SCC_WORKLOAD_TOKEN":self.token()})
        self.assertEqual((p.principal_id,p.motor_id,p.issuer),("cayu-worker","motor-cayu","scc-workloads"))
        self.assertEqual(p.permissions,frozenset({"execution:worker"}))
    def test_motor_claim_cannot_be_changed(self):
        with self.assertRaises(AuthorizationError): self.verifier.resolve({"HTTP_X_SCC_WORKLOAD_TOKEN":self.token(motor_id="motor-other")})
    def test_replay_is_rejected(self):
        env={"HTTP_X_SCC_WORKLOAD_TOKEN":self.token()}; self.verifier.resolve(env)
        with self.assertRaises(AuthorizationError): self.verifier.resolve(env)
    def test_modified_signature_is_rejected(self):
        token=self.token(); token=token[:-1]+("A" if token[-1]!="A" else "B")
        with self.assertRaises(AuthorizationError): self.verifier.resolve({"HTTP_X_SCC_WORKLOAD_TOKEN":token})
    def test_expired_token_is_rejected(self):
        with self.assertRaises(AuthorizationError): self.verifier.resolve({"HTTP_X_SCC_WORKLOAD_TOKEN":self.token(now=100,lifetime_seconds=30)})
if __name__=="__main__": unittest.main()
