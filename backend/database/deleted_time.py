"""``users/{uid}/deletion_times/current``: the time this account's owner deleted.

It belongs to the account, never to a recorder: the next owner of a necklace does not inherit it, and it goes
with the account. Only a deletion of a period or of everything sets it. Deleting single conversations never does.
"""

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from google.cloud.firestore_v1 import transactional

from config.deleted_time import COLLECTION, DOCUMENT, DeletedSpan, DeletedTimeUnreadable, parse_spans
from database._client import get_firestore_client, run_transactional
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access

READ_SECONDS = 3
MAX_SPANS = 50


class DeletedTimeRefused(ValueError):
    """The requested change is not allowed. The text names no account."""


def reference(client: Any, uid: str) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(DOCUMENT)


def read_spans(uid: str, *, firestore_client: Any = None) -> tuple[DeletedSpan, ...]:
    """The deleted spans. Raises when they cannot be read: a failed read is not "nothing was deleted"."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = reference(client, uid).get(retry=None, timeout=READ_SECONDS)
    return parse_spans(snapshot.to_dict() if snapshot.exists else None)


def set_span(
    uid: str,
    *,
    end: datetime,
    start: datetime | None = None,
    everything: bool = False,
    case: str,
    set_by: str,
    now: datetime | None = None,
    apply: bool,
    client: Any = None,
) -> dict[str, Any]:
    """Add one span. A new span never refuses; ``verify_span`` is a separate, later step."""
    now = now or datetime.now(timezone.utc)
    if end.tzinfo is None or (start is not None and start.tzinfo is None):
        raise DeletedTimeRefused('times need a time zone')
    if everything == (start is not None):
        raise DeletedTimeRefused('name a start for a period, or say that everything was deleted')
    if end > now:
        raise DeletedTimeRefused('the deleted time may not reach into the future')
    if start is not None and start >= end:
        raise DeletedTimeRefused('the start must be before the end')
    row = {'start': start, 'end': end, 'set_at': now, 'verified': False, 'case': case, 'set_by': set_by}

    def change(rows: list[dict]) -> list[dict]:
        if any(old['start'] == start and old['end'] == end for old in rows):
            return rows
        if len(rows) >= MAX_SPANS:
            raise DeletedTimeRefused('too many spans on this account')
        return [*rows, row]

    return _change(uid, change, now, apply, client)


def verify_span(
    uid: str, index: int, *, revision: int, verified_by: str, now: datetime | None = None, apply: bool, client: Any
) -> dict[str, Any]:
    """Let one span refuse, after somebody checked that the recorder's clock was right."""
    now = now or datetime.now(timezone.utc)

    def change(rows: list[dict]) -> list[dict]:
        old = _pick(rows, index)
        if old.get('set_by') == verified_by:
            raise DeletedTimeRefused('a second person has to verify it')
        return [
            {**row, 'verified': True, 'verified_by': verified_by, 'verified_at': now} if at == index else row
            for at, row in enumerate(rows)
        ]

    return _change(uid, change, now, apply, client, revision=revision)


def lift_span(
    uid: str, index: int, *, revision: int, now: datetime | None = None, apply: bool, client: Any
) -> dict[str, Any]:
    """Take one span back, so that sound of that time is accepted again."""

    def change(rows: list[dict]) -> list[dict]:
        _pick(rows, index)
        return [row for at, row in enumerate(rows) if at != index]

    return _change(uid, change, now or datetime.now(timezone.utc), apply, client, revision=revision)


def _pick(rows: list[dict], index: int) -> dict:
    if not 0 <= index < len(rows):
        raise DeletedTimeRefused('no such span')
    return rows[index]


def read_document(uid: str, *, firestore_client: Any = None) -> dict[str, Any]:
    """The stored spans with who set them and why, for the Support command."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    document = reference(client, uid).get(timeout=READ_SECONDS).to_dict()
    parse_spans(document)
    return document or {'version': 1, 'revision': 0, 'spans': []}


def _change(
    uid: str,
    change: Callable[[list[dict]], list[dict]],
    now: datetime,
    apply: bool,
    client: Any,
    *,
    revision: int | None = None,
) -> dict[str, Any]:
    client = client if client is not None else get_firestore_client()
    ref = reference(client, uid)
    user = client.collection('users').document(uid)

    @transactional
    def body(transaction: Any) -> dict[str, Any]:
        account = user.get(transaction=transaction)
        document = ref.get(transaction=transaction).to_dict()
        if not account.exists:
            raise DeletedTimeRefused('no such account')
        deletion = account_deletion_document(uid, firestore_client=client).get(transaction=transaction)
        status = (deletion.to_dict() or {}).get('wipe_status')
        if account_deletion_marker_blocks_access(marker_exists=deletion.exists, raw_status=status):
            raise DeletedTimeRefused('the deletion of this account has already started')
        parse_spans(document)
        before: dict[str, Any] = document or {'version': 1, 'revision': 0, 'spans': []}
        # The second look names the state it looked at. Anything else means somebody changed it since.
        if revision is not None and before.get('revision') != revision:
            raise DeletedTimeRefused('the spans changed since you looked: show them again')
        rows = change(list(before['spans']))
        after: dict[str, Any] = {**before, 'spans': rows}
        changed = rows != before['spans']
        if changed:
            after.update(revision=int(before.get('revision') or 0) + 1, updated_at=now)
            parse_spans(after)
            if apply:
                transaction.set(ref, after)
        return {'changed': changed, 'before': before, 'after': after}

    return run_transactional(client, body)


__all__ = [
    'DeletedTimeRefused',
    'DeletedTimeUnreadable',
    'lift_span',
    'read_document',
    'read_spans',
    'reference',
    'set_span',
    'verify_span',
]
