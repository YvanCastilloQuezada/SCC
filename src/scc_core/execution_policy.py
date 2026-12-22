"""Production execution policies for SCC governed dispatch.

Fail-closed by default. Both actions and principal-to-motor assignments must
be explicitly allowlisted.
"""
from __future__ import annotations

import json
import os
from typing import Any, Mapping

from .errors import ValidationError
from .governed_dispatch import DispatchPolicyDecision


class AllowPolicyFromConfig:
    """Allow explicitly listed actions for explicitly assigned principal/motor pairs.

    Configuration via environment or mapping:
      SCC_ALLOWED_ACTIONS: comma-separated list of allowed actions (required)
      SCC_ALLOWED_MOTOR_BINDINGS: JSON array of [principal_id, motor_id] pairs
        (required for any dispatch to be allowed)
      SCC_POLICY_VERSION: policy version string (default "v1")
      SCC_MAX_TOKENS: default max_tokens limit (default 1000)
      SCC_POLICY_EXPIRES_AT: ISO-8601 expiry timestamp (required)

    Motor registration/ACTIVE status is checked separately by SCC MotorRegistry.
    This policy provides the independent principal-to-destination authorization.
    """

    def __init__(
        self,
        *,
        allowed_actions: frozenset[str],
        allowed_motor_bindings: frozenset[tuple[str, str]] = frozenset(),
        policy_version: str = "v1",
        max_tokens: int = 1000,
        expires_at: str,
    ) -> None:
        if not allowed_actions:
            raise ValidationError("allowed_actions cannot be empty")
        if not isinstance(policy_version, str) or not policy_version.strip():
            raise ValidationError("policy_version is required")
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
            raise ValidationError("max_tokens must be a positive integer")
        if not isinstance(expires_at, str) or not expires_at.strip():
            raise ValidationError("expires_at is required (ISO-8601)")
        normalized_bindings: set[tuple[str, str]] = set()
        for binding in allowed_motor_bindings:
            if (
                not isinstance(binding, tuple)
                or len(binding) != 2
                or any(not isinstance(value, str) or not value.strip() for value in binding)
            ):
                raise ValidationError(
                    "allowed_motor_bindings must contain (principal_id, motor_id) pairs"
                )
            normalized_bindings.add((binding[0].strip(), binding[1].strip()))
        self.allowed_actions = frozenset(allowed_actions)
        self.allowed_motor_bindings = frozenset(normalized_bindings)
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
        raw_bindings = values.get("SCC_ALLOWED_MOTOR_BINDINGS", "")
        try:
            decoded_bindings = json.loads(raw_bindings) if raw_bindings else []
        except json.JSONDecodeError:
            raise ValidationError("SCC_ALLOWED_MOTOR_BINDINGS must be valid JSON") from None
        if not isinstance(decoded_bindings, list):
            raise ValidationError("SCC_ALLOWED_MOTOR_BINDINGS must be a JSON array")
        bindings: set[tuple[str, str]] = set()
        for item in decoded_bindings:
            if (
                not isinstance(item, list)
                or len(item) != 2
                or any(not isinstance(value, str) or not value.strip() for value in item)
            ):
                raise ValidationError(
                    "Each SCC_ALLOWED_MOTOR_BINDINGS entry must be [principal_id, motor_id]"
                )
            bindings.add((item[0].strip(), item[1].strip()))
        try:
            max_tokens = int(values.get("SCC_MAX_TOKENS", "1000"))
        except (TypeError, ValueError):
            raise ValidationError("SCC_MAX_TOKENS must be an integer") from None
        expires_at = values.get("SCC_POLICY_EXPIRES_AT", "")
        return cls(
            allowed_actions=actions,
            allowed_motor_bindings=frozenset(bindings),
            policy_version=values.get("SCC_POLICY_VERSION", "v1"),
            max_tokens=max_tokens,
            expires_at=expires_at,
        )

    def evaluate(
        self,
        *,
        principal_id: str,
        motor_id: str,
        project_id: str,
        plan_id: str,
        task_id: str,
        action: str,
        payload: dict[str, Any],
        request_digest: str,
    ) -> DispatchPolicyDecision:
        allowed = (
            action in self.allowed_actions
            and (principal_id, motor_id) in self.allowed_motor_bindings
        )
        if not allowed:
            return DispatchPolicyDecision(
                decision="DENY",
                policy_version=self.policy_version,
                limits={},
                expires_at=self.expires_at,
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
