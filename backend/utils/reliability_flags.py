"""The flag store read behind ``config.reliability_experiments``.

``admits(key, uid)`` answers whether the Omi flag store rule ``key`` admits the account. A thread
reads the store directly (an in-memory evaluation; the store refreshes its snapshot at most every
15 s). An event loop never does: a snapshot refresh is a Redis read and sometimes a Firestore read,
so on a loop the answer is what was last learned for that account and key, and a worker thread
learns it again when that is older than ``REFRESH_SECONDS``. An account never seen by this process
reads as not admitted until that first read lands; ``warm(uid)`` awaits it.

Bound by ``utils.rollout_cohorts.configure_rollout_runtime``, which every serving process and
worker already calls at start.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from collections import OrderedDict
from concurrent.futures import Future
from threading import Lock
from typing import Any, NamedTuple

from config import reliability_experiments
from utils import executors, omi_flags

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 15.0
MAX_ANSWERS = 8192

_lock = Lock()
# (key, uid) -> (admitted, monotonic time learned). Oldest answers leave first.
_answers: OrderedDict[tuple[str, str], tuple[bool, float]] = OrderedDict()


class _Pass(NamedTuple):
    """Every rule of one account, read in one pass from one snapshot. For a decision that needs two rules to agree;
    ``_answers`` can hold them from different reads."""

    admitted: frozenset[str]
    malformed: frozenset[str]
    learned_at: float
    confirmed_at: float  # The store read behind the snapshot: older than learned_at while the store is unreadable.


# An off that the store cannot tell us about ends a paid decision after this long: three of its 60 s polls.
MAX_UNCONFIRMED_SECONDS = 180.0
_passes: OrderedDict[str, _Pass] = OrderedDict()
# Accounts whose rules a worker thread is learning now: one task per account, whatever the key asked for. The
# value is that task (None until it is submitted), which ``warm`` waits for instead of sending a second one.
_refreshing: dict[str, Future[Any] | None] = {}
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
        admitted = resolved is not None and resolved.enabled
    except Exception as error:
        logger.warning('event=reliability_flag outcome=read_failed exception_type=%s', type(error).__name__)
        admitted = False
    with _lock:
        _keep(key, uid, admitted)
    return admitted


def _keep(key: str, uid: str, admitted: bool) -> None:
    """Under ``_lock``."""
    _answers[(key, uid)] = (admitted, _now())
    _answers.move_to_end((key, uid))
    while len(_answers) > MAX_ANSWERS:
        _answers.popitem(last=False)


def _learn_pass(uid: str) -> _Pass:
    """Learn every rule of the account from one snapshot and publish the answers together."""
    try:
        resolved = omi_flags.resolve_all(reliability_experiments.EXPERIMENTS, uid)
        admitted = frozenset(key for key, answer in resolved.items() if answer is not None and answer.enabled)
        malformed = frozenset(key for key, answer in resolved.items() if answer is not None and answer.malformed)
        unconfirmed = omi_flags.confirmed_seconds_ago()
    except Exception as error:
        logger.warning('event=reliability_flag outcome=read_failed exception_type=%s', type(error).__name__)
        admitted = malformed = frozenset()
        unconfirmed = float('inf')
    now = _now()
    learned = _Pass(admitted, malformed, now, now - unconfirmed)
    with _lock:
        for key in reliability_experiments.EXPERIMENTS:
            _keep(key, uid, key in admitted)
        _passes[uid] = learned
        _passes.move_to_end(uid)
        while len(_passes) > MAX_ANSWERS:
            _passes.popitem(last=False)
    return learned


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _learn_all(uid: str) -> None:
    try:
        _learn_pass(uid)
    finally:
        with _lock:
            _refreshing.pop(uid, None)


def _submit(uid: str) -> None:
    learning = executors.get_rollout_executor().submit(contextvars.copy_context().run, _learn_all, uid)
    with _lock:
        if uid in _refreshing:  # Not finished yet.
            _refreshing[uid] = learning


def admits(key: str, uid: str) -> bool:
    if not _on_event_loop():
        return _learn(key, uid)
    with _lock:
        known = _answers.get((key, uid))
        stale = known is None or _now() - known[1] >= REFRESH_SECONDS
    if stale:
        _refresh(uid)
    return known is not None and known[0]


def _refresh(uid: str) -> None:
    with _lock:
        if uid in _refreshing:
            return
        _refreshing[uid] = None
    try:
        _submit(uid)
    except Exception:
        # A full queue or a closing pool: keep the answer held and try again on a later check.
        with _lock:
            _refreshing.pop(uid, None)


def admitted_rules(uid: str, keys: tuple[str, ...]) -> frozenset[str] | None:
    """Which of ``keys`` admit the account, all from one read of the store. None when that is not known: this process
    has not made such a read for the account yet (on an event loop), the store has not been readable for
    ``MAX_UNCONFIRMED_SECONDS``, or one of the rules is malformed."""
    if not _on_event_loop():
        known = _learn_pass(uid)
    else:
        with _lock:
            known = _passes.get(uid)
        if known is None or _now() - known.learned_at >= REFRESH_SECONDS:
            _refresh(uid)
    if known is None or _now() - known.confirmed_at > MAX_UNCONFIRMED_SECONDS or known.malformed.intersection(keys):
        return None
    return known.admitted.intersection(keys)


async def warm(uid: str, key: str | None = None) -> None:
    """Learn the requested rule (or all rules) on a worker thread when the cached answer is stale."""
    now = _now()
    with _lock:
        read = _passes.get(uid)
        fresh = (key is not None or (read is not None and now - read.learned_at < REFRESH_SECONDS)) and all(
            (known := _answers.get((name, uid))) is not None and now - known[1] < REFRESH_SECONDS
            for name in ((key,) if key is not None else reliability_experiments.EXPERIMENTS)
        )
        learning = _refreshing.get(uid)
    if fresh:
        return
    if key is None and learning is not None:
        # Not awaited directly: a cancelled caller must not cancel the task others wait for.
        await asyncio.wait({asyncio.wrap_future(learning)})
    elif key is None:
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


async def warm_everyone(key: str) -> None:
    """Learn on a worker thread whether rule ``key`` admits every account, when that is not fresh."""
    with _lock:
        known = _everyone.get(key)
        fresh = known is not None and _now() - known[1] < REFRESH_SECONDS
    if not fresh:
        await executors.run_blocking(executors.get_rollout_executor(), _learn_everyone, key)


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
        _passes.clear()
        _refreshing.clear()
        _everyone.clear()
        _everyone_refreshing.clear()
        _active.clear()
        _active_refreshing.clear()


def configure() -> None:
    reliability_experiments.configure_resolver(
        admits,
        warm,
        rule_warmer=warm,
        everyone=everyone,
        rule_active=rule_active,
        everyone_payload=everyone_payload,
        admitted_rules=admitted_rules,
        everyone_warmer=warm_everyone,
    )
