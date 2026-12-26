"""Owners for whom the server makes no text from sound: the ``no-server-text`` rollout cohort, empty by default.

For a listed owner no recogniser gets sound, neither ours nor another company's: not live, not from an upload, a
retry or the queue. The sound itself is kept. Phones keep new uploads (``routers/sync.py``), a live session is held
like one over its allowance (``utils/stt_cap_dispatch.py``), and pieces already stored wait in the queue.

``refusal`` answers where sound is admitted. ``require`` is the second check, right before a request with sound leaves:
it finds the owner by ``owner()`` and counts the requests that name none.

The list is read whole, about once a minute per process, and the last good answer is kept. A production process that
could not read it yet does not know who is listed, so it holds every owner's sound for now.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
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
WAIT_SECONDS = 3.0
OFF_MESSAGE = 'Server transcription is off for this account'

READS = Counter('omi_server_text_list_reads', 'Reads of the no-server-text owner list', ['outcome'])
REFUSED = Counter('omi_server_text_refused', 'Requests with sound stopped right before they left', ['provider'])
UNNAMED = Counter('omi_server_text_unnamed', 'Requests with sound that name no owner', ['provider'])
for _outcome in ('ok', 'error'):
    READS.labels(_outcome)
_PROVIDERS = ('deepgram', 'modulate', 'soniox', 'parakeet', 'request')  # request: refused at the API, no provider yet
for _provider in _PROVIDERS:
    REFUSED.labels(_provider)
    UNNAMED.labels(_provider)


class ServerTextOff(RuntimeError):
    """This owner's sound must not reach a recogniser. Nothing was sent."""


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
                self.changed.wait_for(lambda: not self.reading, timeout=WAIT_SECONDS)
        return self.owners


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


def refusal(uid: str | None) -> DispatchReason | None:
    """Why this owner's sound may not become text now, or None when it may."""
    if _list is None or not uid:
        return None
    owners = _list.current()
    if owners is None:
        # Only production has listed owners to protect.
        return DispatchReason.ALLOWANCE_UNAVAILABLE if rollout_environment() == 'prod' else None
    return DispatchReason.SERVER_TEXT_OFF if uid in owners else None


def refused(uid: str | None) -> bool:
    return refusal(uid) is not None


async def refused_async(uid: str) -> bool:
    """For a request handler: the first read of a cold process is waited for off the event loop."""
    from utils.executors import db_executor, run_blocking

    return _list is not None and await run_blocking(db_executor, refused, uid)


_owner: ContextVar[str | None] = ContextVar('server_text_owner', default=None)


@contextmanager
def sound_of(uid: str | None) -> Iterator[None]:
    """Names the owner of the sound that callees send, where no other scope does."""
    token = _owner.set(uid)
    try:
        yield
    finally:
        _owner.reset(token)


def owner() -> str | None:
    from utils.byok import get_byok_uid
    from utils.stt.allowance_session import current
    from utils.stt_cap_dispatch import current_live_admission

    scope, live = current.get(), current_live_admission.get()
    return _owner.get() or (scope.uid if scope else None) or (live.uid if live else None) or get_byok_uid()


def require(provider: str, uid: str | None = None) -> None:
    """The last check before sound leaves for ``provider``."""
    if _list is None:
        return
    label = getattr(provider, 'value', provider)
    label = label if label in _PROVIDERS else 'request'
    uid = uid or owner()
    if uid is None:
        UNNAMED.labels(label).inc()
    elif refused(uid):
        REFUSED.labels(label).inc()
        raise ServerTextOff(OFF_MESSAGE)


async def require_async(provider: str, uid: str | None = None) -> None:
    if _list is None:
        return
    from utils.executors import db_executor, run_blocking

    await run_blocking(db_executor, require, provider, uid or owner())
