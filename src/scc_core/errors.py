"""Typed domain errors exposed by SCC services."""


class SCCError(Exception):
    """Base class for expected SCC domain failures."""


class NotFoundError(SCCError):
    pass


class ConflictError(SCCError):
    pass


class AuthorizationError(SCCError):
    pass


class InvalidTransitionError(SCCError):
    pass


class RuntimeUnavailableError(SCCError):
    pass


class ValidationError(SCCError):
    pass
