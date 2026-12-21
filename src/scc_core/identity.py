"""Provider-neutral authenticated identity contract shared by SCC boundaries.

This module does not authenticate credentials. Instances may only be created
from a trusted verifier or authentication middleware after credential checks.
"""
from __future__ import annotations

from dataclasses import dataclass

from .errors import ValidationError


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Verified subject and granted permissions emitted by a trusted issuer."""

    principal_id: str
    permissions: frozenset[str]
    issuer: str
    motor_id: str | None = None
    credential_key_id: str | None = None
    credential_fingerprint: str | None = None

    def __post_init__(self) -> None:
        if (not isinstance(self.principal_id, str)
                or not self.principal_id.strip()
                or len(self.principal_id) > 256
                or any(ord(char) < 32 or ord(char) == 127 for char in self.principal_id)):
            raise ValidationError("principal_id must contain 1..256 printable characters")
        if (not isinstance(self.issuer, str) or not self.issuer.strip()
                or len(self.issuer) > 256
                or any(ord(char) < 32 or ord(char) == 127 for char in self.issuer)):
            raise ValidationError("principal issuer must contain 1..256 printable characters")
        if not isinstance(self.permissions, frozenset) or any(
            not isinstance(item, str) or not item.strip() or len(item) > 128
            or any(ord(char) < 32 or ord(char) == 127 for char in item)
            for item in self.permissions
        ):
            raise ValidationError("permissions must be a frozenset of valid permission strings")
        object.__setattr__(self, "principal_id", self.principal_id.strip())
        object.__setattr__(self, "issuer", self.issuer.strip())
        if self.motor_id is not None:
            if (not isinstance(self.motor_id, str) or not self.motor_id.strip()
                    or len(self.motor_id) > 128
                    or any(ord(char) < 32 or ord(char) == 127 for char in self.motor_id)):
                raise ValidationError("motor_id must contain 1..128 printable characters")
            object.__setattr__(self, "motor_id", self.motor_id.strip())
        object.__setattr__(
            self, "permissions", frozenset(item.strip() for item in self.permissions)
        )
        if self.credential_key_id is not None and (
            not isinstance(self.credential_key_id, str)
            or not self.credential_key_id.strip()
            or len(self.credential_key_id) > 64
        ):
            raise ValidationError("credential_key_id is invalid")
        if self.credential_fingerprint is not None and (
            not isinstance(self.credential_fingerprint, str)
            or len(self.credential_fingerprint) != 64
            or any(char not in "0123456789abcdef" for char in self.credential_fingerprint)
        ):
            raise ValidationError("credential_fingerprint must be lowercase SHA-256 hex")
