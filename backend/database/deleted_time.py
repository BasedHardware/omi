"""``users/{uid}/deletion_times/current``: the time this account's owner deleted.

It belongs to the account, never to a recorder: the next owner of a necklace does not inherit it, and it goes
with the account. Only a deletion of a period or of everything sets it. Deleting single conversations never does.

Hardly any account has one. ``scoped_spans`` asks a list of those that do, so that nobody else waits for a lookup or
is refused because of one. That list may be ``SCOPE_SECONDS`` old. The checks before a send and inside a commit ask for
the document itself, so a time that was just set is not missed there; only if that fails does the list answer for them.
So whoever sets a time waits ``SCOPE_SECONDS`` before erasing anything.
"""

from collections.abc import Callable
from datetime import datetime, timezone
import logging
import math
import threading
import time
from typing import Any

from google.api_core.exceptions import Aborted, GoogleAPICallError, RetryError

from config.deleted_time import COLLECTION, DOCUMENT, DeletedSpan, DeletedTimeUnreadable, Mode, mode, parse_spans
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


class DeletedTimeUnanswered(DeletedTimeUnreadable):
    """The database answered without saying whether the document exists."""


def reference(client: Any, uid: str) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(DOCUMENT)


def fetch(uid: str, *, client: Any, transaction: Any = None) -> dict[str, Any] | None:
    """The stored document, or None only when the database says that there is none.

    ``DocumentReference.get`` turns an answer without any document into "does not exist". ``get_all`` leaves it out,
    and refuses an answer about another document.
    """
    try:
        answers = list(
            client.get_all([reference(client, uid)], transaction=transaction, retry=None, timeout=READ_SECONDS)
        )
    except ValueError as error:
        raise DeletedTimeUnanswered('another document') from error
    if len(answers) != 1:
        raise DeletedTimeUnanswered('no document')
    return (answers[0].to_dict() or {}) if answers[0].exists else None


def list_accounts(client: Any = None) -> frozenset[str] | None:
    """The accounts that have the document. None if there are too many to list."""
    client = client if client is not None else get_firestore_client()
    group = client.collection_group(COLLECTION)
    snapshots = group.select([]).limit(SCOPE_LIMIT).stream(retry=None, timeout=READ_SECONDS)
    found = [snapshot.reference.parent.parent.id for snapshot in snapshots]
    if len(found) >= SCOPE_LIMIT:
        return None
    # A list that broke off looks like a short one, and an empty one like "nobody".
    counted = [cell.value for row in group.count().get(retry=None, timeout=READ_SECONDS) for cell in row]
    if counted != [len(found)]:
        raise DeletedTimeUnanswered('list')
    return frozenset(found)


class AccountScope:
    """The last list of accounts with a deleted time, and whether it clears one."""

    def __init__(
        self, load: Callable[[], frozenset[str] | None], *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._load, self._clock = load, clock
        self._accounts: frozenset[str] | None = None
        self._at = self._failed_at = -math.inf
        self._refreshing = threading.Lock()

    def clears(self, uid: str, *, within: float = SCOPE_MAX_AGE_SECONDS) -> bool:
        """True only if a list at most ``within`` old proves that this account has no deleted time."""
        if self._age() > SCOPE_SECONDS:
            with self._refreshing:
                if self._age() > SCOPE_SECONDS:
                    self._refresh()
        elif self._age() > REFRESH_SECONDS and self._refreshing.acquire(blocking=False):
            threading.Thread(target=self._refresh_and_release, name='deleted-time-scope', daemon=True).start()
        accounts = self._accounts
        return accounts is not None and self._age() <= within and uid not in accounts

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
    """The deleted spans, from the document itself. Raises when they cannot be read: a failed read is not "nothing was
    deleted". Only an account that a current list clears goes on without the document.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    try:
        document = fetch(uid, client=client, transaction=transaction)
    except Aborted:
        raise  # The transaction starts again.
    except (GoogleAPICallError, RetryError, TimeoutError, DeletedTimeUnanswered):
        if not scope.clears(uid, within=SCOPE_SECONDS):
            raise
        return ()
    return parse_spans(document)


def scoped_spans(uid: str, *, firestore_client: Any = None) -> tuple[DeletedSpan, ...]:
    """Without a read for an account that the list clears. Raises like ``read_spans``."""
    return () if scope.clears(uid) else read_spans(uid, firestore_client=firestore_client)


def deleted_intervals(
    uid: str, *, firestore_client: Any = None, transaction: Any = None, scoped: bool = False
) -> list[dict[str, datetime]]:
    """What a reader of recordings must leave out, in the shape of ``deleted_spans``. Reads nothing unless on."""
    if mode() is not Mode.ON:
        return []
    if scoped:
        spans = scoped_spans(uid, firestore_client=firestore_client)
    else:
        spans = read_spans(uid, firestore_client=firestore_client, transaction=transaction)
    return [
        {
            'start': _EPOCH if span.start is None else datetime.fromtimestamp(span.start, timezone.utc),
            'end': datetime.fromtimestamp(span.end, timezone.utc),
        }
        for span in spans
    ]


__all__ = [
    'DeletedTimeUnanswered',
    'DeletedTimeUnreadable',
    'deleted_intervals',
    'fetch',
    'list_accounts',
    'read_spans',
    'reference',
    'scoped_spans',
]
