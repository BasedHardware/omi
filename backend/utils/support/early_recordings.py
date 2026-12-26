"""``early-recordings`` commands: confirm that an account's early recordings are its owner's own.

A recording without a trusted date that seems older than the account's first pairing carries the
``pre_pairing_quarantined`` mark and is served nowhere, because it may be from someone who used the pendant
before. Support can check that and ``confirm`` the account:

- ``users/{uid}.early_recordings_confirmed_at`` is stamped. Both servers read it with the pairing date, so no
  recording of the account is marked again.
- The mark comes off the account's recordings, so every list, search and screen shows them like any other. They
  are shown as they are stored: nothing is summarized or sent.

``undo`` removes the stamp and puts the mark back on exactly the recordings that ``confirm`` opened. Neither
command erases anything, and a recording that was opened once has no expiry date again.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import home_visibility_index
from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client
from database.support_actions import ActionContext, ActionRecord
from models.pre_pairing_quarantine import (
    CONFIRMED_FIELD,
    QUARANTINE_EXPIRES_FIELD,
    QUARANTINE_FIELD,
    QUARANTINE_REASON,
    utc_datetime,
)

# On a recording that ``confirm`` opened, so that ``undo`` finds it.
OPENED_FIELD = 'early_recording_opened'
_FIELDS = ['recording', 'home_hidden', 'home_hidden_reason']
_BATCH = 300


class EarlyRecordingsCommandError(RuntimeError):
    pass


def _firestore_client() -> Any:
    return account_deletion_firestore_client()


def _confirmed_at(client: Any, uid: str) -> datetime | None:
    snapshot = client.collection('users').document(uid).get([CONFIRMED_FIELD])
    if not snapshot.exists:
        raise EarlyRecordingsCommandError('account not found')
    return utc_datetime((snapshot.to_dict() or {}).get(CONFIRMED_FIELD))


def _marked(client: Any, uid: str) -> Any:
    rows = client.collection('users').document(uid).collection('conversations')
    return rows.where(filter=FieldFilter(QUARANTINE_FIELD, '==', True))


def _opened(client: Any, uid: str) -> Any:
    rows = client.collection('users').document(uid).collection('conversations')
    return rows.where(filter=FieldFilter(OPENED_FIELD, '==', True))


def _count(query: Any) -> dict[str, int]:
    """Conversations and their source recordings, by the only field that tells them apart."""
    sources = [bool((row.to_dict() or {}).get('recording')) for row in query.select(['recording']).stream()]
    return {'conversations': sources.count(False), 'source_recordings': sources.count(True)}


def _open(row: dict[str, Any]) -> dict[str, Any]:
    patch: dict[str, Any] = {
        QUARANTINE_FIELD: False,
        QUARANTINE_EXPIRES_FIELD: firestore.DELETE_FIELD,
        OPENED_FIELD: True,
    }
    if row.get('home_hidden_reason') == QUARANTINE_REASON:
        patch['home_hidden_reason'] = firestore.DELETE_FIELD
        patch['home_hidden'] = False
    return home_visibility_index.stamp(patch, row)


def _close(row: dict[str, Any]) -> dict[str, Any]:
    # Without an expiry date: closing a recording again must never be a step towards erasing it.
    patch = {
        QUARANTINE_FIELD: True,
        'home_hidden': True,
        'home_hidden_reason': QUARANTINE_REASON,
        OPENED_FIELD: firestore.DELETE_FIELD,
    }
    return home_visibility_index.stamp(patch, row)


def _pages(query: Any) -> Iterator[list[Any]]:
    """Every row takes itself out of its own query, so the first page is always the next one."""
    before: set[str] = set()
    while rows := list(query.select(_FIELDS).limit(_BATCH).stream()):
        if before & {row.id for row in rows}:
            raise EarlyRecordingsCommandError('a recording did not change; run the command again')
        before = {row.id for row in rows}
        yield rows


def _change(client: Any, query: Any, patch: Any) -> int:
    changed = 0
    for rows in _pages(query):
        batch = client.batch()
        for row in rows:
            batch.update(row.reference, patch(row.to_dict() or {}))
        batch.commit()
        changed += len(rows)
    return changed


def _view(client: Any, uid: str, confirmed_at: datetime | None, **more: Any) -> dict[str, Any]:
    return {
        'uid': uid,
        'confirmed': confirmed_at is not None,
        'confirmed_at': confirmed_at,
        'closed': _count(_marked(client, uid)),
        'opened': _count(_opened(client, uid)),
        **more,
    }


def status(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    confirmed_at = _confirmed_at(client, args.uid)
    record.summary = {'confirmed': confirmed_at is not None}
    return _view(client, args.uid, confirmed_at)


def _set(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord, *, confirm: bool) -> dict[str, Any]:
    client, uid = _firestore_client(), args.uid
    before = _confirmed_at(client, uid)
    if confirm and account_deletion_document(uid, firestore_client=client).get().exists:
        raise EarlyRecordingsCommandError('account deletion is pending')
    record.summary = {'confirmed_before': before is not None}
    if not ctx.apply:
        return _view(client, uid, before, dry_run=True)
    if (before is not None) != confirm:
        # First, so that no worker marks a recording again while the mark comes off.
        value = datetime.now(timezone.utc) if confirm else firestore.DELETE_FIELD
        client.collection('users').document(uid).update({CONFIRMED_FIELD: value})
    query, patch = (_marked(client, uid), _open) if confirm else (_opened(client, uid), _close)
    changed = _change(client, query, patch)
    record.summary['changed_rows'] = changed
    after = _confirmed_at(client, uid)
    if (after is not None) != confirm:
        raise EarlyRecordingsCommandError('the change did not read back')
    return _view(client, uid, after, changed_rows=changed)


def confirm(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    return _set(args, ctx, record, confirm=True)


def undo(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    return _set(args, ctx, record, confirm=False)


def register(groups: Any) -> None:
    group = groups.add_parser('early-recordings', help="confirm that an account's early recordings are its owner's own")
    actions = group.add_subparsers(dest='action', required=True)
    for name, handler, text in (
        ('status', status, 'whether Support confirmed the account, and how many recordings are closed or opened'),
        ('confirm', confirm, 'open the early recordings of the account (dry run unless --apply)'),
        ('undo', undo, 'close them again (dry run unless --apply)'),
    ):
        parser = actions.add_parser(name, help=text)
        parser.add_argument('uid')
        parser.set_defaults(handler=handler)
