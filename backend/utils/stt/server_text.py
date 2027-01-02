"""Owners for whom the server makes no text from sound: the ``no-server-text`` rollout cohort, empty by default.

For a listed owner no recogniser gets sound, neither ours nor another company's: not live, not from an upload, a
retry or the queue. The sound itself is kept. Phones keep new uploads (``routers/sync.py``), a live session is held
like one over its allowance (``utils/stt_cap_dispatch.py``), and pieces already stored wait in the queue.

``refusal`` answers where sound is admitted. ``utils.stt.server_text_send`` checks again right before a request with
sound leaves. It is a module of its own because the GPU worker binds this list and must not load what that check needs.

The list is read whole, about once a minute per process, and the last good answer is kept. A production process that
could not read it yet does not know who is listed, so it holds every owner's sound for now.
"""

from collections.abc import Callable
from contextvars import copy_context
import asyncio
import logging
from threading import Condition
import time

from prometheus_client import Counter

from config.rollout_cohorts import NO_SERVER_TEXT_COHORT, rollout_environment
from utils.observability.stt_cap_dispatch import DispatchReason

logger = logging.getLogger(__name__)
REFRESH_SECONDS = 60.0
RETRY_SECONDS = 5.0
READ_SECONDS = 10.0  # a cold client needs more than the second a request may spend
WAIT_SECONDS = 3.0  # what one check may wait in a process that did not wait at its start
WARM_SECONDS = 10.0  # what a start may wait: one slow read, or a few that fail at once
OFF_MESSAGE = 'Server transcription is off for this account'
UNREAD_MESSAGE = 'Transcription is starting. Try again in a moment'

READS = Counter('omi_server_text_list_reads', 'Reads of the no-server-text owner list', ['outcome'])
# unbound: a check in a process that never bound the list. unread: one that held sound because no read worked yet.
for _outcome in ('ok', 'error', 'unbound', 'unread'):
    READS.labels(_outcome)


def _read() -> tuple[str, ...]:
    from database.rollout_cohorts import read_cohort_members

    return read_cohort_members(f'{rollout_environment()}:{NO_SERVER_TEXT_COHORT}', timeout=READ_SECONDS)


def _submit(fn: Callable[[], None]) -> None:
    from utils import executors

    executors.get_rollout_executor().submit(copy_context().run, fn)


class OwnerList:
    def __init__(self, reader: Callable[[], tuple[str, ...]] = _read, *, submit=_submit, clock=time.monotonic):
        self.reader, self.submit, self.clock = reader, submit, clock
        self.owners: frozenset[str] | None = None
        self.due = float('-inf')
        self.reading = False
        self.wait = WAIT_SECONDS
        self.changed = Condition()

    def _refresh(self) -> None:
        owners = None
        try:
            owners = frozenset(self.reader())
        except Exception as error:  # SDK errors can carry document paths: never log them.
            logger.warning('event=server_text_list outcome=unavailable exception_type=%s', type(error).__name__)
        READS.labels('error' if owners is None else 'ok').inc()
        with self.changed:
            if owners is not None:
                self.owners = owners
            self.due = self.clock() + (RETRY_SECONDS if owners is None else REFRESH_SECONDS)
            self.reading = False
            self.changed.notify_all()

    def start(self) -> None:
        with self.changed:
            if self.reading or self.clock() < self.due:
                return
            self.reading = True
        try:
            self.submit(self._refresh)
        except Exception:
            with self.changed:
                self.reading = False
                self.due = self.clock() + RETRY_SECONDS

    def current(self) -> frozenset[str] | None:
        """None: never read yet. Only a caller off the event loop waits for the first read."""
        self.start()
        if self.owners is None and not _on_event_loop():
            with self.changed:
                self.changed.wait_for(lambda: not self.reading, timeout=self.wait)
        return self.owners

    async def first(self, seconds: float) -> None:
        """Waits for the first good read, through failed ones, for at most ``seconds``. No check waits after that."""
        end = time.monotonic() + seconds
        while self.owners is None and time.monotonic() < end:
            self.start()
            await asyncio.sleep(0.05)
        self.wait = 0.0


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


_list: OwnerList | None = None  # None: a tool or test that never bound the rollout runtime


def configure() -> None:
    """Bound with the other rollout readers in every process that serves or sends sound."""
    global _list
    if _list is None:
        _list = OwnerList()
    _list.start()


async def warm() -> None:
    """A serving process waits here before its first request. Without a good read it serves all the same, and holds
    sound until there is one: an outage of the list must not keep everything else down."""
    if _list is not None and rollout_environment() == 'prod':
        await _list.first(WARM_SECONDS)


def bound() -> bool:
    return _list is not None


def listed_now(uid: str) -> bool | None:
    """Use the last good list and schedule any due refresh. None means the first read is still missing."""
    if _list is None:
        READS.labels('unbound').inc()
        return False
    _list.start()
    owners = _list.owners
    return None if owners is None else uid in owners


def refusal(uid: str | None) -> DispatchReason | None:
    """Why this owner's sound may not become text now, or None when it may."""
    if _list is None:
        READS.labels('unbound').inc()
    if _list is None or not uid:
        return None
    owners = _list.current()
    if owners is None:
        if rollout_environment() != 'prod':  # Only production has listed owners to protect.
            return None
        READS.labels('unread').inc()
        return DispatchReason.ALLOWANCE_UNAVAILABLE
    return DispatchReason.SERVER_TEXT_OFF if uid in owners else None


def says(reason: DispatchReason) -> str:
    """For the caller. Who is listed is not known yet when the list is unread, so that is never told as switched off."""
    return OFF_MESSAGE if reason is DispatchReason.SERVER_TEXT_OFF else UNREAD_MESSAGE


def closing(reason: DispatchReason) -> tuple[int, str]:
    """How a socket is closed: 1008 for good, 1013 to connect again."""
    return (1008 if reason is DispatchReason.SERVER_TEXT_OFF else 1013), says(reason)


def refused(uid: str | None) -> bool:
    return refusal(uid) is not None


async def refusal_async(uid: str) -> DispatchReason | None:
    """For a request handler: the first read of a cold process is waited for off the event loop."""
    if _list is None:
        return refusal(uid)
    from utils.executors import db_executor, run_blocking

    return await run_blocking(db_executor, refusal, uid)
