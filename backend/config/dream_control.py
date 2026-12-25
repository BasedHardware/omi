"""Dynamic operator kill switch with a ten-second, last-known-state cache."""

import asyncio
import threading
import time

_lock = threading.Lock()
_until = 0.0
_allowed = False
_refreshing = False


def load_flag(*, budget=None):
    from database._client import get_firestore_client
    from database.firestore_retry import within

    ref = get_firestore_client().collection('dream_control').document('global')
    if budget is None:
        snapshot = ref.get(**within(0.5))
    else:
        from utils.other.list_budget import budgeted_document_get

        snapshot = budgeted_document_get(ref, budget, max_timeout=0.5)
    row = snapshot.to_dict() or {}
    return row.get('enabled', True) is True


def cached_allowed() -> bool:
    """Last observed switch state without a refresh."""
    return _allowed


def refresh(*, budget=None):
    from utils.other.list_budget import ListReadBudgetExhausted

    global _until, _allowed, _refreshing
    if budget is None:
        _lock.acquire()
    elif not _lock.acquire(timeout=budget.rpc_timeout()):
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline')
    try:
        if budget is not None and time.monotonic() < _until:
            return _allowed
        try:
            _allowed = load_flag() if budget is None else load_flag(budget=budget)
        except ListReadBudgetExhausted:
            raise
        except Exception:
            # Deny until the first successful read; thereafter retain the last
            # observed state, including an operator stop, during an outage.
            pass
        _until = time.monotonic() + 10
        return _allowed
    finally:
        _refreshing = False
        _lock.release()


def allowed(*, budget=None):
    global _refreshing
    if time.monotonic() < _until or _refreshing:
        return _allowed
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return refresh() if budget is None else refresh(budget=budget)
    # Async tool/model checks never perform Firestore IO on the event loop.
    # Transactional write fences run in the DB executor and also consult this
    # cache, so an observed disable applies to late effects within the TTL.
    from utils.executors import db_executor, submit_with_context

    _refreshing = True
    submit_with_context(db_executor, refresh)
    return _allowed
