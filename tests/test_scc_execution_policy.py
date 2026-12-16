"""Tests for AllowPolicyFromConfig."""
from __future__ import annotations

import pytest

from scc_core.errors import ValidationError
from scc_core.execution_policy import AllowPolicyFromConfig
from scc_core.governed_dispatch import DispatchPolicyDecision


EXP = "2030-01-01T00:00:00+00:00"


def _kwargs():
    return dict(
        principal_id="p1", project_id="prj1", plan_id="pln1",
        task_id="tsk1", action="scc.execute",
        payload={"prompt": "ok"}, request_digest="sha256:" + "a" * 64,
    )


def test_allow_listed_action():
    policy = AllowPolicyFromConfig(
        allowed_actions=frozenset({"scc.execute"}),
        expires_at=EXP,
    )
    decision = policy.evaluate(**_kwargs())
    assert isinstance(decision, DispatchPolicyDecision)
    assert decision.decision == "ALLOW"
    assert decision.limits == {"max_tokens": 1000}
    assert decision.reserved_tokens == 1000
    assert decision.reserved_cost_microunits is None
    assert decision.expires_at == EXP


def test_deny_unlisted_action():
    policy = AllowPolicyFromConfig(
        allowed_actions=frozenset({"other.action"}),
        expires_at=EXP,
    )
    decision = policy.evaluate(**_kwargs())
    assert decision.decision == "DENY"
    assert decision.limits == {}
    assert decision.expires_at == EXP


def test_from_env_parses_comma_list():
    policy = AllowPolicyFromConfig.from_env({
        "SCC_ALLOWED_ACTIONS": "scc.execute, scc.reconcile , scc.audit",
        "SCC_POLICY_VERSION": "v2",
        "SCC_MAX_TOKENS": "500",
        "SCC_POLICY_EXPIRES_AT": EXP,
    })
    assert policy.allowed_actions == frozenset({"scc.execute", "scc.reconcile", "scc.audit"})
    assert policy.policy_version == "v2"
    assert policy.max_tokens == 500
    assert policy.expires_at == EXP


def test_from_env_requires_actions():
    with pytest.raises(ValidationError, match="SCC_ALLOWED_ACTIONS"):
        AllowPolicyFromConfig.from_env({"SCC_POLICY_EXPIRES_AT": EXP})


def test_from_env_rejects_non_numeric_tokens():
    with pytest.raises(ValidationError, match="SCC_MAX_TOKENS"):
        AllowPolicyFromConfig.from_env({
            "SCC_ALLOWED_ACTIONS": "scc.execute",
            "SCC_MAX_TOKENS": "not-a-number",
            "SCC_POLICY_EXPIRES_AT": EXP,
        })


def test_rejects_empty_actions():
    with pytest.raises(ValidationError):
        AllowPolicyFromConfig(
            allowed_actions=frozenset(),
            expires_at=EXP,
        )


def test_rejects_blank_policy_version():
    with pytest.raises(ValidationError):
        AllowPolicyFromConfig(
            allowed_actions=frozenset({"x"}),
            policy_version="   ",
            expires_at=EXP,
        )


def test_rejects_zero_max_tokens():
    with pytest.raises(ValidationError):
        AllowPolicyFromConfig(
            allowed_actions=frozenset({"x"}),
            max_tokens=0,
            expires_at=EXP,
        )


def test_rejects_missing_expires_at():
    with pytest.raises(ValidationError, match="expires_at"):
        AllowPolicyFromConfig(
            allowed_actions=frozenset({"x"}),
            expires_at="",
        )


def test_from_env_reads_expires_at():
    policy = AllowPolicyFromConfig.from_env({
        "SCC_ALLOWED_ACTIONS": "scc.execute",
        "SCC_POLICY_EXPIRES_AT": EXP,
    })
    assert policy.expires_at == EXP
