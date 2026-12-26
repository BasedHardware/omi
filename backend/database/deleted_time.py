"""``users/{uid}/deletion_times/current``: the time this account's owner deleted.

It belongs to the account, never to a recorder: the next owner of a necklace does not inherit it, and it goes
with the account. Only a deletion of a period or of everything sets it. Deleting single conversations never does.

Hardly any account has one. ``scoped_spans`` asks a list of those that do, so that nobody else waits for a lookup or
is refused because of one. That list may be ``SCOPE_SECONDS`` old. The checks before a send and inside a commit read
the document itself, so a time that was just set is never missed there.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import math
import threading
import time
from typing import Any

from config.deleted_time import (
    COLLECTION,
    DOCUMENT,
    DeletedSpan,
    DeletedTimeUnreadable,
    Mode,
    mode,
    parse_lifted,
    parse_spans,
)
from database._client import get_firestore_client

logger = logging.getLogger(__name__)

READ_SECONDS = 3
REFRESH_SECONDS = 60.0
SCOPE_SECONDS = 300.0
RETRY_SECONDS = 30.0
# While its refresh keeps failing the last list still clears accounts for this long.
SCOPE_MAX_AGE_SECONDS = 6 * 3600.0
SCOPE_LIMIT = 2000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def reference(client: Any, uid: str) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(DOCUMENT)


def list_accounts(client: Any = None) -> frozenset[str] | None:
    """The accounts that have the document. None if there are too many to list."""
    client = client if client is not None else get_firestore_client()
    query = client.collection_group(COLLECTION).select([]).limit(SCOPE_LIMIT)
    found = [snapshot.reference.parent.parent.id for snapshot in query.stream(retry=None, timeout=READ_SECONDS)]
    return frozenset(found) if len(found) < SCOPE_LIMIT else None


class AccountScope:
    """The last list of accounts with a deleted time, and whether it clears one."""

    def __init__(
        self, load: Callable[[], frozenset[str] | None], *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._load, self._clock = load, clock
        self._accounts: frozenset[str] | None = None
        self._at = self._failed_at = -math.inf
        self._refreshing = threading.Lock()

    def clears(self, uid: str) -> bool:
        """True only if the list proves that this account has no deleted time."""
        if self._age() > SCOPE_SECONDS:
            with self._refreshing:
                if self._age() > SCOPE_SECONDS:
                    self._refresh()
        elif self._age() > REFRESH_SECONDS and self._refreshing.acquire(blocking=False):
            threading.Thread(target=self._refresh_and_release, name='deleted-time-scope', daemon=True).start()
        accounts = self._accounts
        return accounts is not None and self._age() <= SCOPE_MAX_AGE_SECONDS and uid not in accounts

    def _age(self) -> float:
        return self._clock() - self._at

    def _refresh_and_release(self) -> None:
        try:
            self._refresh()
        finally:
            self._refreshing.release()

    def _refresh(self) -> None:
        asked = self._clock()
        if asked - self._failed_at < RETRY_SECONDS:
            return
        try:
            accounts = self._load()
        except Exception as error:  # noqa: BLE001 - the last list stands
            self._failed_at = asked
            logger.warning('event=deleted_time_scope outcome=error exception_type=%s', type(error).__name__)
            return
        self._accounts, self._at = accounts, asked


scope = AccountScope(list_accounts)


def read_spans(uid: str, *, firestore_client: Any = None, transaction: Any = None) -> tuple[DeletedSpan, ...]:
    """The deleted spans. Raises when they cannot be read: a failed read is not "nothing was deleted"."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = reference(client, uid).get(transaction=transaction, retry=None, timeout=READ_SECONDS)
    return parse_spans(snapshot.to_dict() if snapshot.exists else None)


@dataclass(frozen=True)
class AccountTimes:
    """What the owner deleted, and what of it was taken back since."""

    spans: tuple[DeletedSpan, ...] = ()
    lifted: tuple[DeletedSpan, ...] = ()


def scoped_times(uid: str, *, firestore_client: Any = None) -> AccountTimes:
    """Without a read for an account that the list clears. Raises like ``read_spans``."""
    if scope.clears(uid):
        return AccountTimes()
    client = firestore_client if firestore_client is not None else get_firestore_client()
    document = reference(client, uid).get(retry=None, timeout=READ_SECONDS).to_dict()
    return AccountTimes(parse_spans(document), parse_lifted(document))


def scoped_spans(uid: str, *, firestore_client: Any = None) -> tuple[DeletedSpan, ...]:
    return scoped_times(uid, firestore_client=firestore_client).spans


def spans_in_force(
    uid: str, *, firestore_client: Any = None, transaction: Any = None, scoped: bool = False
) -> tuple[DeletedSpan, ...]:
    """The deleted spans while the switch is on. Reads nothing unless it is."""
    if mode() is not Mode.ON:
        return ()
    if scoped:
        return scoped_spans(uid, firestore_client=firestore_client)
    return read_spans(uid, firestore_client=firestore_client, transaction=transaction)


def as_interval(span: DeletedSpan) -> dict[str, datetime]:
    return {
        'start': _EPOCH if span.start is None else datetime.fromtimestamp(span.start, timezone.utc),
        'end': datetime.fromtimestamp(span.end, timezone.utc),
    }


def deleted_intervals(
    uid: str, *, firestore_client: Any = None, transaction: Any = None, scoped: bool = False
) -> list[dict[str, datetime]]:
    """What a reader of recordings must leave out, in the shape of ``deleted_spans``. Reads nothing unless on."""
    spans = spans_in_force(uid, firestore_client=firestore_client, transaction=transaction, scoped=scoped)
    return [as_interval(span) for span in spans]


__all__ = [
    'AccountTimes',
    'DeletedTimeUnreadable',
    'as_interval',
    'deleted_intervals',
    'list_accounts',
    'read_spans',
    'reference',
    'scoped_spans',
    'scoped_times',
    'spans_in_force',
]
