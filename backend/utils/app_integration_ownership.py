"""Shared failure types for fenced realtime app integration work."""


class AppIntegrationOwnershipLost(RuntimeError):
    """The request token no longer owns the live lease."""


class AppIntegrationAccountBlocked(RuntimeError):
    """Deletion is present or its authority could not be checked."""
