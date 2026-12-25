"""Production execution policies for SCC governed dispatch.

Fail-closed by default. Actions must be explicitly allowlisted.
"""
from __future__ import annotations

import json
import os
from typing import Any, Mapping

from .errors import ValidationError
from .governed_dispatch import DispatchPolicyDecision


class AllowPolicyFromConfig:
    """Allow only explicitly listed actions. Fail-closed.

    Configuration via environment or mapping:
      SCC_ALLOWED_ACTIONS: comma-separated list of allowed actions (required)
      SCC_POLICY_VERSION: policy version string (default "v1")
      SCC_MAX_TOKENS: default max_tokens limit (default 1000)
      SCC_POLICY_EXPIRES_AT: ISO-8601 expiry timestamp (required)
    """

    def __init__(
        self,
        *,
        allowed_actions: frozenset[str],
        policy_version: str = "v1",
        max_tokens: int = 1000,
        expires_at: str,
        allowed_motor_bindings: frozenset[tuple[str, str]] | None = None,
    ) -> None:
        if not allowed_actions:
            raise ValidationError("allowed_actions cannot be empty")
        if not isinstance(policy_version, str) or not policy_version.strip():
            raise ValidationError("policy_version is required")
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
            raise ValidationError("max_tokens must be a positive integer")
        if not isinstance(expires_at, str) or not expires_at.strip():
            raise ValidationError("expires_at is required (ISO-8601)")
        if allowed_motor_bindings is not None:
            if not isinstance(allowed_motor_bindings, frozenset) or any(
                not isinstance(pair, tuple) or len(pair) != 2
                or any(not isinstance(value, str) or not value.strip() for value in pair)
                for pair in allowed_motor_bindings
            ):
                raise ValidationError("allowed_motor_bindings must be a frozenset of (principal_id, motor_id) pairs")
        self.allowed_actions = allowed_actions
        self.allowed_motor_bindings = allowed_motor_bindings
        self.policy_version = policy_version.strip()
        self.max_tokens = max_tokens
        self.expires_at = expires_at.strip()

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "AllowPolicyFromConfig":
        values = os.environ if environ is None else environ
        raw = values.get("SCC_ALLOWED_ACTIONS", "")
        actions = frozenset(a.strip() for a in raw.split(",") if a.strip())
        if not actions:
            raise ValidationError("SCC_ALLOWED_ACTIONS must list at least one action")
        try:
            max_tokens = int(values.get("SCC_MAX_TOKENS", "1000"))
        except (TypeError, ValueError):
            raise ValidationError("SCC_MAX_TOKENS must be an integer") from None
        expires_at = values.get("SCC_POLICY_EXPIRES_AT", "")
        raw_bindings = values.get("SCC_ALLOWED_MOTOR_BINDINGS")
        bindings = None
        if raw_bindings is not None:
            try:
                decoded = json.loads(raw_bindings)
            except (TypeError, ValueError):
                raise ValidationError("SCC_ALLOWED_MOTOR_BINDINGS must be a JSON array of [principal_id,motor_id] pairs") from None
            if not isinstance(decoded, list) or any(
                not isinstance(pair, list) or len(pair) != 2
                or any(not isinstance(value, str) or not value.strip() for value in pair)
                for pair in decoded
            ):
                raise ValidationError("SCC_ALLOWED_MOTOR_BINDINGS contains an invalid principal/motor pair")
            bindings = frozenset((pair[0].strip(), pair[1].strip()) for pair in decoded)
        return cls(
            allowed_actions=actions,
            policy_version=values.get("SCC_POLICY_VERSION", "v1"),
            max_tokens=max_tokens,
            expires_at=expires_at,
            allowed_motor_bindings=bindings,
        )

    def evaluate(
        self,
        *,
        principal_id: str,
        project_id: str,
        motor_id: str | None = None,
        plan_id: str,
        task_id: str,
        action: str,
        payload: dict[str, Any],
        request_digest: str,
    ) -> DispatchPolicyDecision:
        if action not in self.allowed_actions:
            return DispatchPolicyDecision(
                decision="DENY",
                policy_version=self.policy_version,
                limits={},
                expires_at=self.expires_at,
            )
        if self.allowed_motor_bindings is not None and (
            not isinstance(motor_id, str) or (principal_id, motor_id) not in self.allowed_motor_bindings
        ):
            return DispatchPolicyDecision(
                decision="DENY", policy_version=self.policy_version,
                limits={}, expires_at=self.expires_at,
            )
        return DispatchPolicyDecision(
            decision="ALLOW",
            policy_version=self.policy_version,
            limits={"max_tokens": self.max_tokens},
            expires_at=self.expires_at,
            reserved_tokens=self.max_tokens,
            reserved_cost_microunits=None,
        )


__all__ = ["AllowPolicyFromConfig"]
