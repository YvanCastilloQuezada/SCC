"""Narrow SCC policy for dispatching the CAYU opportunity-evaluation workflow."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .errors import ValidationError
from .execution_governance import opportunity_request_digest
from .governed_dispatch import DispatchPolicyDecision


AuthorizationRefVerifier = Callable[
    [str, str, str, str, str, dict[str, Any]], bool
]


def build_execution_authorization_verifier(
    governance_store: Any, *, required_max_tokens: int
) -> AuthorizationRefVerifier:
    """Bind authorization_ref to SCC's durable, revocable execution authorization.

    The referenced record must be ALLOW, unexpired, unrevoked, bound to the
    exact project/plan/task/principal/opportunity request, explicitly allow
    this action, and carry a token ceiling at least as large as the policy reserve.
    """
    if (
        isinstance(required_max_tokens, bool)
        or not isinstance(required_max_tokens, int)
        or required_max_tokens <= 0
    ):
        raise ValidationError("required_max_tokens must be a positive integer")
    if not callable(getattr(governance_store, "get_authorization", None)):
        raise ValidationError("governance_store must expose get_authorization")

    def verify(
        project_id: str,
        plan_id: str,
        task_id: str,
        principal_id: str,
        authorization_ref: str,
        payload: dict[str, Any],
    ) -> bool:
        try:
            authorization = governance_store.get_authorization(authorization_ref)
            request_digest = opportunity_request_digest(
                project_id=project_id,
                plan_id=plan_id,
                scc_task_id=task_id,
                request_id=payload["request_id"],
                idea=payload["idea"],
                context=payload["context"],
            )
            expires_at = datetime.fromisoformat(
                authorization.expires_at.replace("Z", "+00:00")
            )
            limits = authorization.limits
            allowed_actions = (
                limits.get("allowed_actions") if isinstance(limits, dict) else None
            )
            return (
                authorization.authorization_id == authorization_ref
                and authorization.project_id == project_id
                and authorization.plan_id == plan_id
                and authorization.task_id == task_id
                and authorization.principal_id == principal_id
                and authorization.decision == "ALLOW"
                and authorization.revoked_at is None
                and expires_at.tzinfo is not None
                and expires_at > datetime.now(timezone.utc)
                and authorization.request_digest == request_digest
                and isinstance(limits, dict)
                and isinstance(allowed_actions, list)
                and all(isinstance(item, str) for item in allowed_actions)
                and "opportunity.evaluate" in allowed_actions
                and type(limits.get("max_tokens")) is int
                and limits["max_tokens"] >= required_max_tokens
            )
        except Exception:
            return False

    return verify


class OpportunityEvaluationPolicy:
    """Allow only a bounded, approved opportunity evaluation.

    The callback must verify authorization_ref against SCC's authoritative
    approval source. No callback, no approval, malformed payload or any
    callback error means DENY. This policy reserves tokens only; it does not
    assign a monetary price to local GPU inference.
    """

    POLICY_VERSION = "scc-opportunity-evaluation-v1"
    REQUIRED_PAYLOAD_FIELDS = {
        "project_id",
        "plan_id",
        "scc_task_id",
        "request_id",
        "authorization_ref",
        "idea",
        "context",
    }
    OPTIONAL_PAYLOAD_FIELDS = {
        "baseline_approval_ref",
        "idempotency_key",
        "project_context_snapshot",
    }

    def __init__(
        self,
        *,
        max_tokens: int,
        authorization_ref_verifier: AuthorizationRefVerifier,
        ttl_seconds: int = 900,
    ) -> None:
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
            raise ValidationError("max_tokens must be a positive integer")
        if (
            isinstance(ttl_seconds, bool)
            or not isinstance(ttl_seconds, int)
            or not 60 <= ttl_seconds <= 3600
        ):
            raise ValidationError("ttl_seconds must be between 60 and 3600")
        if not callable(authorization_ref_verifier):
            raise ValidationError("authorization_ref_verifier is required")
        self.max_tokens = max_tokens
        self.authorization_ref_verifier = authorization_ref_verifier
        self.ttl_seconds = ttl_seconds

    def _deny(self) -> DispatchPolicyDecision:
        return DispatchPolicyDecision(
            decision="DENY",
            policy_version=self.POLICY_VERSION,
            limits={},
            expires_at=datetime.now(timezone.utc).isoformat(),
        )

    def evaluate(
        self,
        *,
        principal_id: str,
        project_id: str,
        plan_id: str,
        task_id: str,
        action: str,
        payload: dict[str, Any],
        request_digest: str,
    ) -> DispatchPolicyDecision:
        if action != "opportunity.evaluate" or not isinstance(payload, dict):
            return self._deny()
        if (
            not self.REQUIRED_PAYLOAD_FIELDS.issubset(payload)
            or set(payload) - (self.REQUIRED_PAYLOAD_FIELDS | self.OPTIONAL_PAYLOAD_FIELDS)
        ):
            return self._deny()
        if (
            payload.get("project_id") != project_id
            or payload.get("plan_id") != plan_id
            or payload.get("scc_task_id") != task_id
        ):
            return self._deny()
        for field in ("request_id", "authorization_ref", "idea"):
            value = payload.get(field)
            if not isinstance(value, str) or not value.strip():
                return self._deny()
        if not isinstance(payload.get("context"), dict):
            return self._deny()
        if not isinstance(principal_id, str) or not principal_id.strip():
            return self._deny()
        if not isinstance(request_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", request_digest):
            return self._deny()

        try:
            approved = self.authorization_ref_verifier(
                project_id,
                plan_id,
                task_id,
                principal_id,
                payload["authorization_ref"],
                payload,
            )
        except Exception:
            return self._deny()
        if approved is not True:
            return self._deny()

        now = datetime.now(timezone.utc)
        return DispatchPolicyDecision(
            decision="ALLOW",
            policy_version=self.POLICY_VERSION,
            limits={"max_tokens": self.max_tokens},
            expires_at=(now + timedelta(seconds=self.ttl_seconds)).isoformat(),
            reserved_tokens=self.max_tokens,
            reserved_cost_microunits=None,
        )
