"""Set, show and take back the time an owner deleted. Only the Support command does this.

Apart from the reader (``database.deleted_time``), because the GPU image reads the time and must not carry this.
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud.firestore_v1 import FieldFilter, transactional

from config.conversations_v3 import SPEECH_LANDED_FIELD
from config.deleted_time import Mode, mode, parse_spans
from database._client import get_firestore_client, run_transactional
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.deleted_time import fetch, reference

MAX_SPANS = 50
# A recording is shorter than this, and speech that landed this long before the time was set may be built after it.
_SLACK = timedelta(days=1)


class DeletedTimeRefused(ValueError):
    """The requested change is not allowed. The text names no account."""


def set_span(
    uid: str,
    *,
    end: datetime,
    start: datetime | None = None,
    everything: bool = False,
    case: str,
    set_by: str,
    revision: int | None = None,
    now: datetime | None = None,
    apply: bool,
    client: Any = None,
) -> dict[str, Any]:
    """Add one span to the state somebody looked at."""
    now = now or datetime.now(timezone.utc)
    if end.tzinfo is None or (start is not None and start.tzinfo is None):
        raise DeletedTimeRefused('times need a time zone')
    if everything == (start is not None):
        raise DeletedTimeRefused('name a start for a period, or say that everything was deleted')
    if end > now:
        raise DeletedTimeRefused('the deleted time may not reach into the future')
    if start is not None and start >= end:
        raise DeletedTimeRefused('the start must be before the end')
    row = {'start': start, 'end': end, 'set_at': now, 'case': case, 'set_by': set_by}

    def change(rows: list[dict]) -> list[dict]:
        if any(old['start'] == start and old['end'] == end for old in rows):
            return rows
        if len(rows) >= MAX_SPANS:
            raise DeletedTimeRefused('too many spans on this account')
        return [*rows, row]

    return _change(uid, change, now, apply, client, revision=revision)


def lift_span(
    uid: str, index: int, *, revision: int, now: datetime | None = None, apply: bool, client: Any
) -> dict[str, Any]:
    """Take one span back, so that sound of that time is accepted again, also files that grew old while they waited."""

    def change(rows: list[dict]) -> list[dict]:
        _pick(rows, index)
        return [row for at, row in enumerate(rows) if at != index]

    return _change(uid, change, now or datetime.now(timezone.utc), apply, client, revision=revision)


def held_recordings(uid: str, *, client: Any = None) -> list[str]:
    """The recordings a builder may have built without their lines from a time that was taken back since."""
    client = client if client is not None else get_firestore_client()
    lifted = read_document(uid, firestore_client=client).get('lifted') or []
    conversations = client.collection('users').document(uid).collection('conversations')
    found: dict[str, None] = {}
    for span in lifted:
        query = conversations.where(filter=FieldFilter('started_at', '<', span['end']))
        if span['start'] is not None:
            query = query.where(filter=FieldFilter('started_at', '>=', span['start'] - _SLACK))
        for doc in query.select(['recording', 'deleted', SPEECH_LANDED_FIELD]).stream():
            row = doc.to_dict() or {}
            landed = row.get(SPEECH_LANDED_FIELD)
            if row.get('recording') and not row.get('deleted') and (not landed or landed >= span['set_at'] - _SLACK):
                found[doc.id] = None
    return list(found)


def _pick(rows: list[dict], index: int) -> dict:
    if not 0 <= index < len(rows):
        raise DeletedTimeRefused('no such span')
    return rows[index]


def read_document(uid: str, *, firestore_client: Any = None) -> dict[str, Any]:
    """The stored spans with who set them and why, for the Support command."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    document = fetch(uid, client=client)
    parse_spans(document)
    return document or {'version': 1, 'revision': 0, 'spans': []}


def _change(
    uid: str,
    change: Callable[[list[dict]], list[dict]],
    now: datetime,
    apply: bool,
    client: Any,
    *,
    revision: int | None,
) -> dict[str, Any]:
    if apply and mode() is not Mode.ON:
        raise DeletedTimeRefused('DELETED_TIME_ENABLED is off here: nothing is written')
    if apply and revision is None:
        raise DeletedTimeRefused('look first: run it without --apply, then name the revision under "before"')
    client = client if client is not None else get_firestore_client()
    ref = reference(client, uid)
    user = client.collection('users').document(uid)

    @transactional
    def body(transaction: Any) -> dict[str, Any]:
        account = user.get(transaction=transaction)
        document = fetch(uid, client=client, transaction=transaction)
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
        if taken_back := [{**row, 'lifted_at': now} for row in before['spans'] if row not in rows]:
            after['lifted'] = [*(before.get('lifted') or []), *taken_back][-MAX_SPANS:]
        if changed:
            after.update(revision=int(before.get('revision') or 0) + 1, updated_at=now)
            parse_spans(after)
            if apply:
                transaction.set(ref, after)
        return {'changed': changed, 'before': before, 'after': after}

    return run_transactional(client, body)


__all__ = ['DeletedTimeRefused', 'held_recordings', 'lift_span', 'read_document', 'set_span']
