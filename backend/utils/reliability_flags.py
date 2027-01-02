"""The flag store read behind ``config.reliability_experiments``.

``admits(key, uid)`` answers whether the Omi flag store rule ``key`` admits the account. A thread
reads the store directly (an in-memory evaluation; the store refreshes its snapshot at most every
15 s). An event loop never does: a snapshot refresh is a Redis read and sometimes a Firestore read,
so on a loop the answer is what was last learned for that account and key, and a worker thread
learns it again when that is older than ``REFRESH_SECONDS``. An account never seen by this process
reads as not admitted until that first read lands; ``warm(uid)`` awaits it. The names in
``reliability_experiments.DEFAULT_ON`` follow the rule already in memory then, and are admitted when there is no
rule to read.

Bound by ``utils.rollout_cohorts.configure_rollout_runtime``, which every serving process and
worker already calls at start.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from collections import OrderedDict
from threading import Lock

from config import reliability_experiments
from utils import executors, omi_flags
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 15.0
MAX_ANSWERS = 8192

_lock = Lock()
# (key, uid) -> (admitted, monotonic time learned). Oldest answers leave first.
_answers: OrderedDict[tuple[str, str], tuple[bool, float]] = OrderedDict()
# Accounts whose rules a worker thread is learning now: one task per account, whatever the key asked for.
_refreshing: set[str] = set()
# key -> (admits every account, monotonic time learned, the rule's payload while it does), and the keys a
# worker thread is learning now.
_everyone: dict[str, tuple[bool, float, str | None]] = {}
_everyone_refreshing: set[str] = set()
_active: dict[str, tuple[bool, float]] = {}
_active_refreshing: set[str] = set()


def _now() -> float:
    return time.monotonic()


def _learn(key: str, uid: str) -> bool:
    try:
        resolved = omi_flags.resolve(key, uid)
        admitted = key in reliability_experiments.DEFAULT_ON if resolved is None else resolved.enabled
    except Exception as error:
        logger.warning('event=reliability_flag outcome=read_failed exception_type=%s', type(error).__name__)
        admitted = key in reliability_experiments.DEFAULT_ON
        if admitted:
            record_fallback(
                component='feature_flags',
                from_mode='store',
                to_mode='default_on',
                reason='other',
                outcome='degraded',
                log=logger,
                failure_subtype=type(error).__name__[:64],
            )
    with _lock:
        _answers[(key, uid)] = (admitted, _now())
        _answers.move_to_end((key, uid))
        while len(_answers) > MAX_ANSWERS:
            _answers.popitem(last=False)
    return admitted


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _learn_all(uid: str) -> None:
    try:
        for key in reliability_experiments.EXPERIMENTS:
            _learn(key, uid)
    finally:
        with _lock:
            _refreshing.discard(uid)


def _submit(uid: str) -> None:
    executors.get_rollout_executor().submit(contextvars.copy_context().run, _learn_all, uid)


def _unlearned(key: str, uid: str) -> bool:
    """The answer on an event loop for an account this process has not read: off, and for a ``DEFAULT_ON`` name on
    unless the rule already in memory turns it off."""
    if key not in reliability_experiments.DEFAULT_ON:
        return False
    rule = omi_flags.held_snapshot().rules.get(key)
    return rule is None or omi_flags.evaluate(rule, uid).enabled


def admits(key: str, uid: str) -> bool:
    if not _on_event_loop():
        return _learn(key, uid)
    with _lock:
        known = _answers.get((key, uid))
        stale = known is None or _now() - known[1] >= REFRESH_SECONDS
        refresh = stale and uid not in _refreshing
        if refresh:
            _refreshing.add(uid)
    if refresh:
        try:
            _submit(uid)
        except Exception:
            # A full queue or a closing pool: keep the answer held and try again on a later check.
            with _lock:
                _refreshing.discard(uid)
    return known[0] if known is not None else _unlearned(key, uid)


async def warm(uid: str, key: str | None = None) -> None:
    """Learn the requested rule (or all rules) on a worker thread when the cached answer is stale."""
    now = _now()
    with _lock:
        fresh = all(
            (known := _answers.get((name, uid))) is not None and now - known[1] < REFRESH_SECONDS
            for name in ((key,) if key is not None else reliability_experiments.EXPERIMENTS)
        )
    if fresh:
        return
    if key is None:
        await executors.run_blocking(executors.get_rollout_executor(), _learn_all, uid)
    else:
        await executors.run_blocking(executors.get_rollout_executor(), _learn, key, uid)


def _learn_everyone(key: str) -> tuple[bool, str | None]:
    try:
        rule = omi_flags.snapshot().rules.get(key)
        admitted = rule is not None and omi_flags.admits_everyone(rule)
        payload = rule.payload if rule is not None and admitted else None
    except Exception as error:
        logger.warning('event=reliability_flag outcome=read_failed exception_type=%s', type(error).__name__)
        admitted, payload = False, None
    with _lock:
        _everyone[key] = (admitted, _now(), payload)
        _everyone_refreshing.discard(key)
    return admitted, payload


def _everyone_answer(key: str) -> tuple[bool, str | None]:
    if not _on_event_loop():
        return _learn_everyone(key)
    with _lock:
        known = _everyone.get(key)
        stale = known is None or _now() - known[1] >= REFRESH_SECONDS
        refresh = stale and key not in _everyone_refreshing
        if refresh:
            _everyone_refreshing.add(key)
    if refresh:
        try:
            executors.get_rollout_executor().submit(contextvars.copy_context().run, _learn_everyone, key)
        except Exception:
            with _lock:
                _everyone_refreshing.discard(key)
    return (known[0], known[2]) if known is not None else (False, None)


def everyone(key: str) -> bool:
    """Whether rule ``key`` admits every account. Like ``admits``: read directly on a thread, and on an
    event loop answered from what was last learned while a worker thread learns it again."""
    return _everyone_answer(key)[0]


def everyone_payload(key: str) -> str | None:
    """The payload (JSON text) of rule ``key`` while it admits every account, else None: the same read
    as ``everyone``, so it never blocks an event loop and a rule that is off carries nothing."""
    return _everyone_answer(key)[1]


def _learn_active(key: str) -> bool:
    try:
        rule = omi_flags.snapshot().rules.get(key)
        active = rule is not None and rule.active
    except Exception as error:
        logger.warning('event=reliability_flag outcome=read_failed exception_type=%s', type(error).__name__)
        active = False
    with _lock:
        _active[key] = (active, _now())
        _active_refreshing.discard(key)
    return active


def rule_active(key: str) -> bool:
    """Whether ``key`` has an active rule at any percentage, whoever it admits. Like ``everyone``: read
    directly on a thread, and on an event loop answered from what was last learned while a worker thread
    learns it again."""
    if not _on_event_loop():
        return _learn_active(key)
    with _lock:
        known = _active.get(key)
        stale = known is None or _now() - known[1] >= REFRESH_SECONDS
        refresh = stale and key not in _active_refreshing
        if refresh:
            _active_refreshing.add(key)
    if refresh:
        try:
            executors.get_rollout_executor().submit(contextvars.copy_context().run, _learn_active, key)
        except Exception:
            with _lock:
                _active_refreshing.discard(key)
    return known is not None and known[0]


def reset() -> None:
    """Forget every answer (tests)."""
    with _lock:
        _answers.clear()
        _refreshing.clear()
        _everyone.clear()
        _everyone_refreshing.clear()
        _active.clear()
        _active_refreshing.clear()


def configure() -> None:
    reliability_experiments.configure_resolver(
        admits, warm, rule_warmer=warm, everyone=everyone, rule_active=rule_active, everyone_payload=everyone_payload
    )
