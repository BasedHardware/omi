"""Owner-only view of restricted memories. Read at each list request, never at import."""

from config.refactor_modes import default_on

# Kill switch: on unless set to a false word. Off ignores include_own_sensitive on GET /v3/memories.
MEMORY_OWN_SENSITIVE_ENV = 'MEMORY_OWN_SENSITIVE_ENABLED'


def own_sensitive_enabled() -> bool:
    return default_on(MEMORY_OWN_SENSITIVE_ENV)
