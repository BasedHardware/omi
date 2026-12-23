"""Operator control for the canonical memory delivery canary."""

from config.refactor_modes import default_on

CANONICAL_MEMORY_OUTBOX_DRAIN_ENV = "CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED"


def canonical_memory_outbox_drain_enabled() -> bool:
    return default_on(CANONICAL_MEMORY_OUTBOX_DRAIN_ENV)
