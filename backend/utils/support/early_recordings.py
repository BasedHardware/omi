"""``early-recordings`` commands: open chosen early recordings of an account for its owner.

A recording without a trusted date that seems older than the account's first pairing carries the
``pre_pairing_quarantined`` mark and is served nowhere, because it may be from someone who used the pendant
before. When Support has checked that certain recordings are the owner's own, ``open`` takes a list of them:

- Each recording on the list gets ``early_recording_opened`` in place of the mark. Nothing else on the account
  changes: every other marked recording stays closed, and a later one is judged by its date as before.
- A card made from recordings opens with them only when every one of its recordings is open.
- They are shown as they are stored: nothing is summarized or sent.

``open`` changes nothing yet: the rule for proving that a recording is the owner's own is not approved, so the
applied command is refused. The change that brings the approved rule opens it. The dry run works.

``undo`` puts the mark back on everything that is open on the account. Neither command erases anything
or sets an expiry date; a card that is rebuilt while it is closed gets the usual one.
"""

from __future__ import annotations

import argparse
import hashlib
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import home_visibility_index
from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client
from database.support_actions import ActionContext, ActionRecord
from models.pre_pairing_quarantine import (
    OPENED_FIELD,
    QUARANTINE_EXPIRES_FIELD,
    QUARANTINE_FIELD,
    QUARANTINE_HOLD_FIELD,
    QUARANTINE_REASON,
    is_opened,
    is_pre_pairing_quarantine_held,
    is_pre_pairing_quarantined,
)
from utils.support import waiting_recordings

MAX_RECORDINGS = 2000
# Set by the change that brings the approved rule for proving that a recording is the owner's own.
PROOF_RULE_APPROVED: bool = False
_FIELDS = [
    'recording',
    'deleted',
    'v3_derived',
    'v3_recording_ids',
    'home_hidden',
    'home_hidden_reason',
    QUARANTINE_FIELD,
    QUARANTINE_HOLD_FIELD,
    OPENED_FIELD,
]
_BATCH = 100


class EarlyRecordingsCommandError(RuntimeError):
    pass


def _firestore_client() -> Any:
    return account_deletion_firestore_client()


def _account(client: Any, uid: str) -> Any:
    account = client.collection('users').document(uid)
    if not account.get(['created_at']).exists:
        raise EarlyRecordingsCommandError('account not found')
    return account


def _marked(account: Any) -> Any:
    return account.collection('conversations').where(filter=FieldFilter(QUARANTINE_FIELD, '==', True))


def _opened(account: Any) -> Any:
    return account.collection('conversations').where(filter=FieldFilter(OPENED_FIELD, '==', True))


def _rows(query: Any) -> dict[str, dict[str, Any]]:
    return {row.id: row.to_dict() or {} for row in query.select(_FIELDS).stream()}


def _count(rows: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Conversations and their source recordings, by the only field that tells them apart."""
    sources = [bool(row.get('recording')) for row in rows]
    return {'conversations': sources.count(False), 'source_recordings': sources.count(True)}


def _view(account: Any, **more: Any) -> dict[str, Any]:
    closed, opened = _rows(_marked(account)), _rows(_opened(account))
    return {'uid': account.id, 'closed': _count(closed.values()), 'opened': _count(opened.values()), **more}


def _read(client: Any, account: Any, ids: Sequence[str], transaction: Any = None) -> dict[str, dict[str, Any]]:
    """The stored rows; one that is missing or has a deletion marker is ``{'deleted': True}``."""
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), _BATCH):
        some = ids[start : start + _BATCH]
        kept = [account.collection('conversations').document(rid) for rid in some]
        gone = [account.collection('deleted_conversations').document(rid) for rid in some]
        rows = client.get_all(kept, field_paths=_FIELDS, transaction=transaction)
        markers = client.get_all(gone, field_paths=['conversation_id'], transaction=transaction)
        found |= {row.id: (row.to_dict() or {}) if row.exists else {'deleted': True} for row in rows}
        found |= {marker.id: {'deleted': True} for marker in markers if marker.exists}
    return found


def _refusal(row: dict[str, Any]) -> str | None:
    if row.get('deleted'):
        return 'missing or deleted'
    if row.get('v3_derived'):
        return 'made from recordings; list those instead'
    if is_pre_pairing_quarantine_held(row):
        return 'on hold'
    if not is_pre_pairing_quarantined(row) and not is_opened(row):
        return 'not closed as early'
    return None


def _check(rows: Iterable[dict[str, Any]]) -> None:
    reasons = [reason for row in rows if (reason := _refusal(row))]
    if reasons:
        counts = '; '.join(f'{reasons.count(reason)} {reason}' for reason in sorted(set(reasons)))
        raise EarlyRecordingsCommandError(f'the list has recordings that cannot be opened: {counts}')


def _may_open(card: dict[str, Any], sources: dict[str, dict[str, Any]], listed: Iterable[str] = ()) -> bool:
    ids, listed = card.get('v3_recording_ids') or [], set(listed)
    every = bool(ids) and all(
        rid in listed or (is_opened(sources[rid]) and not sources[rid].get('deleted')) for rid in ids
    )
    return every and not card.get('deleted') and not is_pre_pairing_quarantine_held(card)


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
    # Without an expiry date: this command must never be a step towards erasing a recording.
    patch = {
        QUARANTINE_FIELD: True,
        'home_hidden': True,
        'home_hidden_reason': QUARANTINE_REASON,
        OPENED_FIELD: firestore.DELETE_FIELD,
    }
    return home_visibility_index.stamp(patch, row)


def _open_recordings(client: Any, account: Any, ids: Sequence[str]) -> int:
    def change(transaction: Any) -> int:
        rows = _read(client, account, ids, transaction)
        _check(rows.values())
        closed = {rid: row for rid, row in rows.items() if not is_opened(row)}
        for rid, row in closed.items():
            transaction.update(account.collection('conversations').document(rid), _open(row))
        return len(closed)

    return firestore.transactional(change)(client.transaction())


def _open_card(client: Any, account: Any, cid: str) -> bool:
    """Read the card and its recordings together, so that a rebuild in between cannot open a mixed card."""

    def change(transaction: Any) -> bool:
        card = _read(client, account, [cid], transaction)[cid]
        sources = _read(client, account, card.get('v3_recording_ids') or [], transaction)
        if not is_pre_pairing_quarantined(card) or not _may_open(card, sources):
            return is_opened(card)
        transaction.update(account.collection('conversations').document(cid), _open(card))
        return True

    return firestore.transactional(change)(client.transaction())


def _cards(client: Any, account: Any, ids: set[str]) -> dict[str, bool]:
    """Each closed card with a recording from the list, and whether opening the list opens it."""
    marked = _rows(_marked(account))
    cards = {
        cid: row
        for cid, row in marked.items()
        if row.get('v3_derived') and ids & {*(row.get('v3_recording_ids') or ())}
    }
    others = sorted({rid for card in cards.values() for rid in card['v3_recording_ids']} - ids)
    sources = _read(client, account, others)
    return {cid: _may_open(card, sources, ids) for cid, card in cards.items()}


def checksum(ids: Iterable[str]) -> str:
    """SHA-256 of the different ids in order, one per line. It binds an approval to one list."""
    return hashlib.sha256(''.join(f'{rid}\n' for rid in sorted(set(ids))).encode()).hexdigest()


def _listed(recordings: Sequence[str]) -> list[str]:
    ids = sorted(set(recordings))
    if not 0 < len(ids) <= MAX_RECORDINGS:
        raise EarlyRecordingsCommandError(f'the list must name 1 to {MAX_RECORDINGS} recordings')
    if any(not rid or '/' in rid or rid != rid.strip() or len(rid) > 200 for rid in ids):
        raise EarlyRecordingsCommandError('the list has something that is not a recording id')
    return ids


def status(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    account = _account(client, args.uid)
    return {**_view(account), **waiting_recordings.waiting(client, account)}


def open_listed(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    ids = _listed(args.recordings)
    digest = checksum(ids)
    if ctx.apply and not PROOF_RULE_APPROVED:
        raise EarlyRecordingsCommandError(
            "early recordings cannot be opened yet: the rule for proving that a recording is the owner's own"
            ' is not approved; nothing was changed'
        )
    client = _firestore_client()
    account = _account(client, args.uid)
    record.summary = {'listed': len(ids), 'sha256': digest}
    if ctx.apply and args.sha256 != digest:
        raise EarlyRecordingsCommandError('--sha256 must be the checksum that the dry run of this list printed')
    if account_deletion_document(args.uid, firestore_client=client).get().exists:
        raise EarlyRecordingsCommandError('account deletion is pending')
    rows = _read(client, account, ids)
    _check(rows.values())
    cards = _cards(client, account, set(ids))
    if not ctx.apply:
        return _view(
            account,
            dry_run=True,
            can_open_now=PROOF_RULE_APPROVED,
            sha256=digest,
            listed=len(ids),
            would_open=sum(not is_opened(row) for row in rows.values()),
            cards_would_open=sum(cards.values()),
            cards_stay_closed=len(cards) - sum(cards.values()),
        )
    # Recordings first: a card may only follow recordings that are already open.
    changed = sum(_open_recordings(client, account, ids[at : at + _BATCH]) for at in range(0, len(ids), _BATCH))
    opened = sum(_open_card(client, account, cid) for cid in _cards(client, account, set(ids)))
    if not all(is_opened(row) for row in _read(client, account, ids).values()):
        raise EarlyRecordingsCommandError('the change did not read back; run the command again')
    stay = len(_cards(client, account, set(ids)))
    record.summary.update(opened=changed, cards_opened=opened, cards_stay_closed=stay)
    return _view(
        account, sha256=digest, listed=len(ids), opened_now=changed, cards_opened=opened, cards_stay_closed=stay
    )


def undo(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    client = _firestore_client()
    account = _account(client, args.uid)
    if not ctx.apply:
        return _view(account, dry_run=True)
    changed = 0
    # Recordings first: a rebuild that starts after them cannot open a card, and one from before is in the second look.
    for cards in (False, True):
        rows = [(cid, row) for cid, row in _rows(_opened(account)).items() if cards or not row.get('v3_derived')]
        for at in range(0, len(rows), _BATCH):
            batch = client.batch()
            for cid, row in rows[at : at + _BATCH]:
                batch.update(account.collection('conversations').document(cid), _close(row))
            batch.commit()
        changed += len(rows)
    record.summary = {'closed': changed}
    if _rows(_opened(account)):
        raise EarlyRecordingsCommandError('the change did not read back; run the command again')
    return _view(account, closed_now=changed)


def _ids_file(path: str) -> list[str]:
    try:
        return [line.strip() for line in Path(path).read_text().splitlines() if line.strip()]
    except (OSError, UnicodeDecodeError):
        raise argparse.ArgumentTypeError('the list cannot be read') from None


def register(groups: Any) -> None:
    group = groups.add_parser('early-recordings', help='open chosen early recordings of an account for its owner')
    actions = group.add_subparsers(dest='action', required=True)
    for name, handler, text in (
        ('status', status, 'how many recordings wait, since when and why; how many are closed and opened'),
        ('open', open_listed, 'open the listed recordings (dry run unless --apply)'),
        ('undo', undo, 'close everything that is open again (dry run unless --apply)'),
    ):
        parser = actions.add_parser(name, help=text)
        parser.add_argument('uid')
        if name == 'open':
            parser.add_argument(
                '--recordings', type=_ids_file, required=True, help='file with one recording id per line'
            )
            parser.add_argument('--sha256', help='checksum from the dry run; required with --apply')
        parser.set_defaults(handler=handler)
