from __future__ import annotations

import unittest

from scc_core.execution_policy import AllowPolicyFromConfig
from scc_core.errors import ValidationError


class AllowPolicyMotorScopeTests(unittest.TestCase):
    def make_policy(self, bindings):
        return AllowPolicyFromConfig(
            allowed_actions=frozenset({"evaluate", "run_tests"}),
            allowed_motor_bindings=frozenset(bindings),
            policy_version="motor-scope-test-v1",
            max_tokens=2048,
            expires_at="2099-01-01T00:00:00+00:00",
        )

    def evaluate(self, policy, *, principal="dispatcher-a", motor="motor-cayu-1",
                 action="evaluate"):
        return policy.evaluate(
            principal_id=principal,
            motor_id=motor,
            project_id="project-1",
            plan_id="plan-1",
            task_id="task-1",
            action=action,
            payload={},
            request_digest="a" * 64,
        )

    def test_exact_principal_motor_assignment_is_allowed(self):
        policy = self.make_policy({("dispatcher-a", "motor-cayu-1")})
        decision = self.evaluate(policy)
        self.assertEqual(decision.decision, "ALLOW")
        self.assertEqual(decision.reserved_tokens, 2048)

    def test_other_motor_is_denied_for_same_principal(self):
        policy = self.make_policy({("dispatcher-a", "motor-cayu-1")})
        self.assertEqual(
            self.evaluate(policy, motor="motor-opencode-2").decision, "DENY"
        )

    def test_other_principal_is_denied_for_same_motor(self):
        policy = self.make_policy({("dispatcher-a", "motor-cayu-1")})
        self.assertEqual(
            self.evaluate(policy, principal="dispatcher-b").decision, "DENY"
        )

    def test_unlisted_action_is_denied_even_for_assigned_motor(self):
        policy = self.make_policy({("dispatcher-a", "motor-cayu-1")})
        self.assertEqual(
            self.evaluate(policy, action="delete_project").decision, "DENY"
        )

    def test_empty_motor_assignments_fail_closed(self):
        policy = self.make_policy(set())
        self.assertEqual(self.evaluate(policy).decision, "DENY")

    def test_environment_binding_configuration_is_parsed(self):
        policy = AllowPolicyFromConfig.from_env({
            "SCC_ALLOWED_ACTIONS": "evaluate, run_tests",
            "SCC_ALLOWED_MOTOR_BINDINGS":
                '[["dispatcher-a","motor-cayu-1"]]',
            "SCC_POLICY_VERSION": "env-test-v1",
            "SCC_MAX_TOKENS": "1024",
            "SCC_POLICY_EXPIRES_AT": "2099-01-01T00:00:00+00:00",
        })
        self.assertEqual(self.evaluate(policy).decision, "ALLOW")

    def test_malformed_environment_bindings_are_rejected(self):
        with self.assertRaises(ValidationError):
            AllowPolicyFromConfig.from_env({
                "SCC_ALLOWED_ACTIONS": "evaluate",
                "SCC_ALLOWED_MOTOR_BINDINGS": '[["dispatcher-a"]]',
                "SCC_POLICY_EXPIRES_AT": "2099-01-01T00:00:00+00:00",
            })


if __name__ == "__main__":
    unittest.main()
