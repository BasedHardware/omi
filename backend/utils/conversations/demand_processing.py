"""Demand scheduling is retired. What remains answers released clients and callers that still import it."""


def promote_conversation_effects(uid: str, conversation_id: str) -> None:
    return


def observe_surface(uid: str, session: str, payload: dict, *, now: float | None = None) -> None:
    return


def process_recent(uid: str, *, hours: int = 6, limit: int = 20) -> dict:
    if not uid:
        raise PermissionError('authenticated owner required')
    if type(hours) is not int or not 1 <= hours <= 6 or type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('hours must be 1..6 and limit 1..20')
    return {'status': 'disabled', 'ready': False}


def lazy_enrichment_enabled(uid: str) -> bool:
    return False
