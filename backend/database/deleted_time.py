"""``users/{uid}/deletion_times/current``: the time this account's owner deleted.

Every process that takes or sends sound keeps the whole list in memory and asks for it again each minute, so no request
reads anything because of it. A failed refresh keeps the last list and counts an alarm. Only without a list from the last
``LEASE_SECONDS`` (a new process, or an outage) is one account looked up directly. That raises an alarm each time a
process starts to do it. If that fails too the caller hears ``DeletedTimeUnreadable``. Only an explicit opt-in permits a
complete older list for up to ``OLD_LIST_SECONDS`` from the start of its read. Production leaves this disabled.

So a new time holds in every process at the latest ``LEASE_SECONDS`` after it was set, unless one raises ``old_list``. The
runbook lets nobody erase before an hour without that alarm.

What was held is listed under ``users/{uid}/deletion_held`` for a person: time, length, device and reason, no content.
"""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
import logging
import math
import threading
import time
from typing import Any

from google.api_core.exceptions import AlreadyExists

from config.deleted_time import (
    COLLECTION,
    DOCUMENT,
    NOTHING,
    SETTLED_SECONDS,
    Account,
    DeletedTimeUnreadable,
    Mode,
    Verdict,
    item_id,
    judge,
    mode,
    parse,
    readable,
    sound,
)
from database._client import get_data_plane_firestore_client
from utils.executors import db_executor, run_blocking, start_background_task
from utils.observability.deleted_time import ACCOUNTS, Alarm, Site, alarm, observe
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

HELD = 'deletion_held'
REFRESH_SECONDS = 60.0
RETRY_SECONDS = 10.0
# Two renewals may fail. A longer lease would let a process go on without a new time for as long.
LEASE_SECONDS = 150.0
# What a process may miss at most. The runbook waits an hour without the alarm before a new time counts.
OLD_LIST_SECONDS = 1800.0
FIRST_LIST_SECONDS = 3.0
LIST_READ_SECONDS = 10
ACCOUNT_READ_SECONDS = 1

PHONES = ('ios', 'android')
NO_ANSWER = 'no answer'

# None: this account has a document that cannot be understood.
Listed = Mapping[str, Account | None]


class _NoList(Exception):
    """No list that is young enough."""


def reference(client: Any, uid: str) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(DOCUMENT)


def fetch(uid: str, *, client: Any, transaction: Any = None) -> dict[str, Any] | None:
    """The stored document, or None only when the database says that there is none.

    ``DocumentReference.get`` turns an answer without any document into "does not exist". ``get_all`` leaves it out.
    """
    answers = list(
        client.get_all([reference(client, uid)], transaction=transaction, retry=None, timeout=ACCOUNT_READ_SECONDS)
    )
    if len(answers) != 1:
        raise DeletedTimeUnreadable(NO_ANSWER)
    return (answers[0].to_dict() or {}) if answers[0].exists else None


def list_accounts(client: Any = None) -> dict[str, Account | None]:
    client = client if client is not None else get_data_plane_firestore_client()
    listed: dict[str, Account | None] = {}
    for snapshot in client.collection_group(COLLECTION).stream(retry=None, timeout=LIST_READ_SECONDS):
        # Only ``users/{uid}/deletion_times/current``: the query finds this name anywhere in the database.
        path = snapshot.reference.path.split('/')
        if len(path) != 4 or path[0] != 'users' or path[3] != DOCUMENT:
            continue
        uid = path[1]
        try:
            listed[uid] = parse(snapshot.to_dict() or {})
        except DeletedTimeUnreadable:
            listed[uid] = None
    return listed


def _read_account(uid: str) -> Account:
    return parse(fetch(uid, client=get_data_plane_firestore_client()))


class Borders:
    """The list in memory, the thread that renews it, and what to do without one."""

    def __init__(
        self,
        load: Callable[[], Listed] = list_accounts,
        read: Callable[[str], Account] = _read_account,
        *,
        clock: Callable[[], float] = time.monotonic,
        allow_old_list: bool = False,
    ) -> None:
        self._load, self._read, self._clock = load, read, clock
        # Replaced as one: an old list must never pass with the age of a new one.
        self._last: tuple[float, Listed] = (-math.inf, {})
        self._tries, self._tried = 0, threading.Condition()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._direct = False
        self._old = -1
        self._allow_old_list = allow_old_list
        self._connections: dict[Callable[[Account], None], tuple[str, float | None]] = {}

    def follow(self, uid: str, notify: Callable[[Account], None]) -> Callable[[], None]:
        """Register before checking memory so a concurrent refresh cannot miss this connection."""
        with self._tried:
            self._connections[notify] = (uid, None)

        def close() -> None:
            with self._tried:
                # A cutoff can already exist even if the last list missed it.
                self._connections[notify] = (uid, time.time())

        return close

    def start(self) -> None:
        with self._tried:
            if self._thread is None:
                thread = threading.Thread(target=self._renew, name='deleted-time', daemon=True)
                thread.start()
                self._thread = thread

    def _renew(self) -> None:
        while True:
            self._wake.wait(REFRESH_SECONDS if self.refresh() else RETRY_SECONDS)
            self._wake.clear()

    def refresh(self) -> bool:
        asked, wall, listed = self._clock(), time.time(), None
        try:
            listed = self._load()
        except Exception as error:  # noqa: BLE001 - the last list stands. SDK errors can carry a document path
            alarm(Alarm.REFRESH_FAILED, error)
        pending: list[tuple[Callable[[Account], None], Account]] = []
        with self._tried:
            if listed is not None:
                self._last, self._direct = (asked, listed), False
                ACCOUNTS.set(len(listed))
            for notify, (uid, ended) in list(self._connections.items()):
                found = listed.get(uid) if listed is not None else None
                if found and found.spans and (ended is None or ended >= found.since):
                    pending.append((notify, found))
                if ended is not None and ended <= wall and (listed is not None or wall - ended > LEASE_SECONDS):
                    del self._connections[notify]
            self._tries += 1
            self._tried.notify_all()
        for notify, found in pending:
            notify(found)
        return listed is not None

    def known(self, uid: str, *, lease: float = LEASE_SECONDS) -> Account:
        """From memory only."""
        asked, listed = self._last
        if self._clock() - asked > lease:
            raise _NoList
        account = listed.get(uid, NOTHING)
        if account is None:
            raise DeletedTimeUnreadable('account')
        return account

    def of(self, uid: str) -> Account:
        try:
            return self.known(uid)
        except _NoList:
            pass
        self.start()
        with self._tried:
            if not self._direct:
                # Also after a long sleep: a container without a request gets no processor time.
                seen = self._tries
                self._wake.set()
                self._tried.wait_for(lambda: self._tries > seen, FIRST_LIST_SECONDS)
        try:
            return self.known(uid)
        except _NoList:
            pass
        with self._tried:
            entered, self._direct = not self._direct, True
        if entered:
            alarm(Alarm.DIRECT_LOOKUP)
        try:
            return self._read(uid)
        except DeletedTimeUnreadable as error:
            if error.args != (NO_ANSWER,):
                raise  # The document is there and says something that nobody understands.
            failure = error
        except Exception as error:
            failure = error
        if not self._allow_old_list:
            raise DeletedTimeUnreadable(type(failure).__name__) from failure
        try:
            found = self.known(uid, lease=OLD_LIST_SECONDS)
        except _NoList:
            raise DeletedTimeUnreadable(type(failure).__name__) from failure
        with self._tried:
            entered, self._old = self._old != self._tries, self._tries
        if entered:  # Once for each failed refresh, so it goes on for as long as this does.
            alarm(Alarm.OLD_LIST, failure)
            record_fallback(
                component='sync_dispatch',
                from_mode='deleted_time_lookup',
                to_mode='old_list',
                reason='gate_unavailable',
                outcome='degraded',
            )
        return found


borders = Borders()


def start() -> None:
    """Load the first list as the process starts. Without it the first request does."""
    if mode() is Mode.ON:
        borders.start()


def account(uid: str) -> Account:
    """What this owner deleted. May wait for a new process's first list: not for the event loop."""
    return NOTHING if mode() is Mode.OFF else borders.of(uid)


async def account_async(uid: str) -> Account:
    """The same for the event loop, which goes on at once with the list in memory."""
    if mode() is Mode.OFF:
        return NOTHING
    try:
        return borders.known(uid)
    except _NoList:
        return await run_blocking(db_executor, borders.of, uid)


def holds(uid: str, job: Mapping[str, Any], site: Site) -> bool:
    """Whether a stored piece must wait, by the clock its row carries. Raises if that cannot be known."""
    found = account(uid)
    return bool(found.spans) and _held_piece(uid, found, job, site)


async def holds_async(uid: str, job: Mapping[str, Any], site: Site) -> bool:
    found = await account_async(uid)
    return bool(found.spans) and await run_blocking(db_executor, _held_piece, uid, found, job, site)


def _held_piece(uid: str, found: Account, job: Mapping[str, Any], site: Site) -> bool:
    start, seconds = (float(job.get(key) or 0.0) for key in ('capture_at', 'duration_seconds'))
    binding = job.get('projection_binding') or {}
    marked = job.get('capture_time_trust') == 'untrusted' or job.get('capture_clock_reset')
    trusted = not marked and (binding.get('native_record') is True or _proven_upload(found, job, binding))
    key = f"piece:{job.get('segment_id')}"
    verdict = judge(found, start, seconds, trusted=trusted, item=item_id(key))
    observe(site, verdict)
    if verdict is Verdict.HOLD:
        reason = 'deleted_time' if trusted and sound(start) and sound(seconds) else 'no_sure_date'
        device = binding.get('client_device_id') or binding.get('client_platform')
        row = {'what': 'piece', 'start': start, 'seconds': seconds, 'device': device, 'reason': reason}
        list_held(uid, {key: row})
    return verdict is Verdict.HOLD


def _proven_upload(found: Account, job: Mapping[str, Any], binding: Mapping[str, Any]) -> bool:
    """Only the phone app marks an upload whose time it guessed, and only the door sees whether this one is new enough
    to. So it counts only if it came in after the door knew the time. What the server recorded live needs no mark."""
    sender = binding.get('client_platform') or str(binding.get('client_device_id') or '').partition('_')[0]
    # Sound that a hold kept first gets a new place in the queue, with the time it came in beside it.
    came = [job.get('enqueued_at'), *(at for at in [job.get('held_accepted_at')] if at)]
    settled = found.since + SETTLED_SECONDS
    return sender in PHONES and all(isinstance(at, (int, float)) and at >= settled for at in came)


def list_held(uid: str, rows: Mapping[str, dict[str, Any]]) -> None:
    """Show a person what waits. One row for each piece, however often it comes.

    Sound that no person can find would wait for ever. So if this fails the caller must have it come again soon.
    """
    if not rows:
        return
    now = datetime.now(timezone.utc)
    try:
        batch = get_data_plane_firestore_client().batch()
        for key, row in rows.items():
            batch.set(_held(uid, key), {**readable(row), 'last_at': now}, merge=True)
        batch.commit(retry=None, timeout=ACCOUNT_READ_SECONDS)
    except Exception as error:  # noqa: BLE001
        alarm(Alarm.NOT_LISTED, error)
        raise DeletedTimeUnreadable('not listed') from None


def waited_before(uid: str, keys: Sequence[str]) -> list[bool]:
    """Of each file: did it wait for a person? It then keeps its right to be taken in, however old it got meanwhile."""
    client = get_data_plane_firestore_client()
    try:
        refs = [_held(uid, key) for key in keys]
        found = client.get_all(refs, field_paths=['reason'], retry=None, timeout=ACCOUNT_READ_SECONDS)
        reasons = {doc.id: (doc.to_dict() or {}).get('reason') for doc in found}
        if any(ref.id not in reasons for ref in refs):
            raise ValueError('no answer')
    except Exception as error:  # noqa: BLE001 - unknown is not "never waited": the final refusal would follow
        raise DeletedTimeUnreadable('list not read') from error
    return [reasons.get(ref.id) in ('deleted_time', 'no_sure_date') for ref in refs]


async def watch_connection(
    uid: str, *, device: str | None, source: str | None, own_provider: bool
) -> Callable[[], None]:
    """Keep the socket in the next refresh even if the current list predates a new cutoff."""
    if mode() is Mode.OFF:
        return lambda: None
    loop, owner = asyncio.get_running_loop(), threading.current_thread()
    connected = time.time()
    noted: float | None = None

    async def record(found: Account | None) -> None:
        nonlocal noted
        noted = await run_blocking(db_executor, _first_connection, uid, device, source, own_provider, connected, found)

    def schedule(found: Account | None) -> None:
        if found is None or (found.spans and found.since != noted):
            start_background_task(record(found), name='deleted_time_connection')

    def on_refresh(found: Account) -> None:
        # The list is renewed on a separate thread. Database writes must never delay its next refresh.
        try:
            if threading.current_thread() is owner:
                schedule(found)
            else:
                loop.call_soon_threadsafe(schedule, found)
        except RuntimeError:  # event loop shut down
            alarm(Alarm.FIRST_CONNECTION)

    close = borders.follow(uid, on_refresh)
    try:
        schedule(borders.known(uid))
    except (_NoList, DeletedTimeUnreadable):
        schedule(None)
    return close


def _first_connection(
    uid: str, device: str | None, source: str | None, own_provider: bool, connected: float, found: Account | None
) -> float | None:
    try:
        found = found or account(uid)
        if not found.spans:
            return None
        # By when a time was set last: after each time the next connection is a first one again.
        key = f'connection:{found.since}:{device}:{source}'
        row = {'what': 'connection', 'device': device, 'source': source, 'own_provider': own_provider}
        now = datetime.now(timezone.utc)
        try:
            _held(uid, key).create(
                {**row, 'start': max(connected, found.since), 'last_at': now}, retry=None, timeout=ACCOUNT_READ_SECONDS
            )
        except AlreadyExists:
            return found.since
    except Exception as error:  # noqa: BLE001 - unknown is not "seen before"
        alarm(Alarm.FIRST_CONNECTION, error)
        return None
    alarm(Alarm.FIRST_CONNECTION)
    return found.since


def _held(uid: str, key: str) -> Any:
    return get_data_plane_firestore_client().collection('users').document(uid).collection(HELD).document(item_id(key))


__all__ = [
    'HELD',
    'Borders',
    'account',
    'account_async',
    'borders',
    'fetch',
    'holds',
    'holds_async',
    'list_accounts',
    'list_held',
    'reference',
    'start',
    'waited_before',
    'watch_connection',
]
