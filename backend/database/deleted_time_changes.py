"""Set, show and take back the time an owner deleted, and list what waits because of it. Only the Support command does this.

Apart from the reader (``database.deleted_time``), because the GPU image reads the time and must not carry this.
"""

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any

from google.cloud.firestore_v1 import transactional

from config.deleted_time import (
    MARGIN_SECONDS,
    Account,
    Mode,
    Verdict,
    judge,
    let_through as opened,
    mode,
    parse,
    readable,
)
from database._client import get_firestore_client, run_transactional
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.deleted_time import ACCOUNT_READ_SECONDS, HELD, fetch, reference
from database.legal_holds import (
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
    assert_legal_hold_inactive_transaction,
)

# Of each kind. Four full ones stay well below the 1 MiB of a document.
MAX_ROWS = 500
PAGE = 500
_LISTS = ('spans', 'passes', 'lifted', 'items')


class DeletedTimeRefused(ValueError):
    """The requested change is not allowed. The text names no account."""


def _overlap(one: dict, other: dict) -> bool:
    return (one['start'] is None or one['start'] < other['end']) and (
        other['start'] is None or other['start'] < one['end']
    )


def set_span(
    uid: str, *, start: datetime | None, end: datetime, everything: bool, case: str, set_by: str, **given: Any
) -> dict[str, Any]:
    """Add one deleted time. It ends what was let through of it before, also if it already stands: the newer word counts.

    A single item was let through because it has no time, so nothing shows that it is outside this one: it waits again.
    """
    if everything == (start is not None):
        raise DeletedTimeRefused('name a start for a period, or say that everything was deleted')
    if end.tzinfo is not None and end > given['now'] - timedelta(seconds=MARGIN_SECONDS):
        raise DeletedTimeRefused(
            f'the time must end at least {MARGIN_SECONDS / 3600:.0f} hours ago: a clock can be so far off, and what is '
            'recorded from now on must not wait'
        )
    row = _row(start, end, case, set_by, given['now'])

    def change(document: dict[str, Any]) -> dict[str, Any]:
        others = [old for old in document['spans'] if (old['start'], old['end']) != (start, end)]
        passes = [old for old in document['passes'] if not _overlap(old, row)]
        if len(others) < len(document['spans']) and passes == document['passes'] and not document['items']:
            return document
        return {**document, 'spans': [*others, row], 'passes': passes, 'items': []}

    return _change(uid, change, unless_legally_held=True, **given)


def let_through(uid: str, *, start: datetime, end: datetime, case: str, set_by: str, **given: Any) -> dict[str, Any]:
    """Accept what lies whole in this time, at any age and also without a sure date."""
    row = _row(start, end, case, set_by, given['now'])

    def change(document: dict[str, Any]) -> dict[str, Any]:
        # A longer time takes the place of the ones inside it. Who allowed those is in the record of support actions.
        others = [old for old in document['passes'] if not (start <= old['start'] and old['end'] <= end)]
        return {**document, 'passes': [*others, row]}

    return _change(uid, change, **given)


def let_item_through(uid: str, *, item: str, case: str, set_by: str, **given: Any) -> dict[str, Any]:
    """Accept one listed thing that has no time of its own. One with a time is named by it: the check before it is
    transcribed knows it by its time only."""
    client = given['client'] = given['client'] if given['client'] is not None else get_firestore_client()
    held = _rows(client, uid).document(item).get(timeout=ACCOUNT_READ_SECONDS).to_dict()
    if held is None or held.get('what') == 'connection':
        raise DeletedTimeRefused('nothing with this name waits')
    if has_time(held):
        raise DeletedTimeRefused('this one has a time: use its --from and --before')
    row = {'item': item, 'set_at': given['now'], 'case': case, 'set_by': set_by}

    def change(document: dict[str, Any]) -> dict[str, Any]:
        if any(old['item'] == item for old in document['items']):
            return document
        return {**document, 'items': [*document['items'], row]}

    return _change(uid, change, **given)


def lift_span(uid: str, *, index: int, **given: Any) -> dict[str, Any]:
    """Take one deleted time back. Its sound is accepted again, also files that grew too old while they waited.

    Only this one: what another deleted time covers as well goes on waiting, so this adds no pass.
    """

    def change(document: dict[str, Any]) -> dict[str, Any]:
        spans = list(document['spans'])
        if not 0 <= index < len(spans):
            raise DeletedTimeRefused('no such span')
        taken = {**spans.pop(index), 'lifted_at': given['now']}
        return {**document, 'spans': spans, 'lifted': [*document['lifted'], taken]}

    return _change(uid, change, **given)


def read_document(uid: str, *, client: Any = None) -> dict[str, Any]:
    """The stored times with who set them and why."""
    return _complete(fetch(uid, client=client if client is not None else get_firestore_client()))


def held_rows(uid: str, *, client: Any = None, after: str | None = None) -> list[dict[str, Any]]:
    """One page of what waited for a person, in the order of its names. ``after`` is the last name of the page before."""
    rows = _rows(client if client is not None else get_firestore_client(), uid)
    query = rows.order_by('__name__').limit(PAGE)
    if after is not None:
        query = query.start_after({'__name__': rows.document(after)})
    return [{**readable(doc.to_dict() or {}), 'item': doc.id} for doc in query.stream()]


def all_held_rows(uid: str, *, client: Any = None) -> Iterator[dict[str, Any]]:
    after = None
    while page := held_rows(uid, client=client, after=after):
        yield from page
        after = page[-1]['item']


def has_time(row: dict[str, Any]) -> bool:
    return row.get('start') is not None and row.get('seconds') is not None


def waits(account: Account, row: dict[str, Any]) -> bool:
    """Whether a listed thing would still be stopped, by the times as they are now."""
    start, seconds, item = row.get('start'), row.get('seconds'), row['item']
    if row.get('reason') == 'too_old':
        return bool(account.spans) and not opened(account, start, seconds or 0.0, item)
    return judge(account, start, seconds, trusted=row.get('reason') == 'deleted_time', item=item) is Verdict.HOLD


def _rows(client: Any, uid: str) -> Any:
    return client.collection('users').document(uid).collection(HELD)


def _row(start: datetime | None, end: datetime, case: str, set_by: str, now: datetime) -> dict[str, Any]:
    if end.tzinfo is None or (start is not None and start.tzinfo is None):
        raise DeletedTimeRefused('times need a time zone')
    if end > now:
        raise DeletedTimeRefused('the time may not reach into the future')
    if start is not None and start >= end:
        raise DeletedTimeRefused('the start must be before the end')
    return {'start': start, 'end': end, 'set_at': now, 'case': case, 'set_by': set_by}


def _complete(document: dict[str, Any] | None) -> dict[str, Any]:
    parse(document)
    return {'version': 1, 'revision': 0, **{name: [] for name in _LISTS}, **(document or {})}


def _refuse_legal_hold(transaction: Any, client: Any, uid: str) -> None:
    """What a legal hold keeps must go on arriving. Read with the change, so that no hold lands in between."""
    try:
        assert_legal_hold_inactive_transaction(transaction, client, uid=uid)
    except LegalHoldActive as error:
        raise DeletedTimeRefused('this account is under a legal hold') from error
    except LegalHoldAuthorityUnavailable as error:
        raise DeletedTimeRefused('the legal hold of this account cannot be read') from error


def _change(
    uid: str,
    change: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    now: datetime,
    apply: bool,
    client: Any,
    revision: int | None,
    unless_legally_held: bool = False,
) -> dict[str, Any]:
    if apply and mode() is not Mode.ON:
        raise DeletedTimeRefused('DELETED_TIME_ENABLED is off here: nothing is written')
    if apply and revision is None:
        raise DeletedTimeRefused('look first: run it without --apply, then name the revision under "before"')
    client = client if client is not None else get_firestore_client()
    user = client.collection('users').document(uid)

    @transactional
    def body(transaction: Any) -> dict[str, Any]:
        account = user.get(transaction=transaction)
        before = _complete(fetch(uid, client=client, transaction=transaction))
        if not account.exists:
            raise DeletedTimeRefused('no such account')
        deletion = account_deletion_document(uid, firestore_client=client).get(transaction=transaction)
        status = (deletion.to_dict() or {}).get('wipe_status')
        if account_deletion_marker_blocks_access(marker_exists=deletion.exists, raw_status=status):
            raise DeletedTimeRefused('the deletion of this account has already started')
        if unless_legally_held:
            _refuse_legal_hold(transaction, client, uid)
        # The second look names the state it looked at. Anything else means somebody changed it since.
        if revision is not None and before['revision'] != revision:
            raise DeletedTimeRefused('the times changed since you looked: show them again')
        after = change(before)
        changed = after != before
        if changed:
            if max(len(after[rows]) for rows in _LISTS) > MAX_ROWS:
                raise DeletedTimeRefused('too many times on this account')
            after = {**after, 'revision': int(before['revision']) + 1, 'updated_at': now}
            parse(after)
            if apply:
                transaction.set(reference(client, uid), after)
        return {'changed': changed, 'before': before, 'after': after}

    return run_transactional(client, body)


__all__ = [
    'DeletedTimeRefused',
    'all_held_rows',
    'has_time',
    'held_rows',
    'let_item_through',
    'let_through',
    'lift_span',
    'read_document',
    'set_span',
    'waits',
]
