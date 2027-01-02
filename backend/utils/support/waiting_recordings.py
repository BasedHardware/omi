"""How many recordings of one account wait until it is clear that they are the owner's, since when, and why.

Read by ``early-recordings status``. The answer has counts and days only, never a title, text or recording id.
A card made from recordings is not counted: its recordings are.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

from database import legal_holds
from database.account_deletion_marker import account_deletion_document
from database.recording_cuts import SEND_BLOCKED
from models.pre_pairing_quarantine import (
    QUARANTINE_FIELD,
    QUARANTINE_HOLD_FIELD,
    QUARANTINE_REASON,
    is_pre_pairing_quarantine_held,
    is_pre_pairing_quarantined,
    utc_datetime,
)

BEFORE_PAIRING = 'from_before_first_pairing'
NOT_CONFIRMED = 'owner_not_confirmed_yet'
# The second mark is set by the rule for undated recordings of a second pendant.
_MARKS = {QUARANTINE_FIELD: True, 'pairing_pending': True}
_HIDDEN_REASONS = (QUARANTINE_REASON, 'pairing_pending')
# The first of these that a recording has is when it began to wait. ``created_at`` can be the pendant's wrong clock.
_SINCE = ('pairing_pending_since', 'pairing_receipt_at', 'arrival_at')
_FLAGS = (
    *_MARKS,
    'pairing_review',
    QUARANTINE_HOLD_FIELD,
    'deleted',
    'discarded',
    'v3_derived',
    'v3_audio_erased',
    'v3_audio_purge_pending',
)
# Parts that the owner deleted: already cut, or waiting to be.
_CUTS = ('deleted_spans', SEND_BLOCKED)
_FIELDS = [*_FLAGS, *_CUTS, *_SINCE, 'home_hidden_reason', 'sync_merged_into']
_BATCH = 100


def _marked(account: Any) -> dict[str, dict[str, Any]]:
    rows = account.collection('conversations')
    filters = [FieldFilter(field, '==', value) for field, value in _MARKS.items()]
    filters += [FieldFilter('home_hidden_reason', '==', reason) for reason in _HIDDEN_REASONS]
    return {row.id: row.to_dict() or {} for each in filters for row in rows.where(filter=each).select(_FIELDS).stream()}


def _exists(snapshot: Any) -> bool:
    if not isinstance(snapshot.exists, bool):
        raise TypeError('it is not clear whether a stored record exists')
    return snapshot.exists


def _deleted(client: Any, account: Any, ids: list[str]) -> set[str]:
    refs = [account.collection('deleted_conversations').document(rid) for rid in ids]
    return {
        marker.id
        for start in range(0, len(refs), _BATCH)
        for marker in client.get_all(refs[start : start + _BATCH], field_paths=['conversation_id'])
        if _exists(marker)
    }


def _readable(row: Mapping[str, Any]) -> bool:
    """Each stored detail has the type that its writer gives it, so none is taken for its opposite."""
    return (
        all(row.get(field) is None or isinstance(row[field], bool) for field in _FLAGS)
        and all(row.get(field) is None or isinstance(row[field], list) for field in _CUTS)
        and all(
            row.get(field) is None or isinstance(row[field], str)
            for field in ('home_hidden_reason', 'sync_merged_into')
        )
    )


def _is_unconfirmed(row: Mapping[str, Any]) -> bool:
    """It waits for the owner check and for nothing else."""
    reason = row.get('home_hidden_reason')
    return row.get(QUARANTINE_FIELD) in (None, False) and (
        reason == 'pairing_pending' or (reason is None and row.get('pairing_pending') is True)
    )


def _summary(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    found = [next((when for field in _SINCE if (when := utc_datetime(row.get(field)))), None) for row in rows]
    known = [when for when in found if when]
    return {'recordings': len(found), 'since': min(known).date().isoformat() if known else None}


def waiting(client: Any, account: Any) -> dict[str, Any]:
    """The part of ``early-recordings status`` that answers "is something of mine missing?"."""
    marked = {rid: row for rid, row in _marked(account).items() if row.get('deleted') is not True}
    gone = _deleted(client, account, sorted(marked))
    present = [row for rid, row in marked.items() if rid not in gone]
    kept = [row for row in present if not (row.get('v3_derived') or row.get('sync_merged_into'))]
    erased = ('v3_audio_erased', 'v3_audio_purge_pending', *_CUTS)
    stored = [row for row in kept if not any(row.get(field) for field in erased)]
    waits = [row for row in stored if not row.get('discarded')]
    early = [row for row in waits if is_pre_pairing_quarantined(row)]
    unconfirmed = [row for row in waits if _is_unconfirmed(row)]
    # Cards, merged recordings and those without speech are not counted as waiting, but what is stored on them still
    # stops the reply.
    unclear = sum(not _readable(row) for row in present) + sum(
        _readable(row) and not is_pre_pairing_quarantined(row) and not _is_unconfirmed(row) for row in waits
    )
    on_hold = sum(is_pre_pairing_quarantine_held(row) for row in present)
    hold = legal_holds.read_legal_hold(account.id, firestore_client=client)
    deletion = _exists(account_deletion_document(account.id, firestore_client=client).get())
    # The approved reply says that an owner's recording appears by itself. An early one only appears when Support
    # opens it.
    stops = {
        'nothing is waiting': not waits,
        'account deletion is pending': deletion,
        'a legal hold exists': bool(on_hold or (hold and hold['active'])),
        'the sound of a recording is erased': len(kept) > len(stored),
        'a recording is from before the first pairing': any(is_pre_pairing_quarantined(row) for row in present),
        'stored details of a recording are unclear': unclear > 0,
    }
    return {
        'customer_reply': {
            'may_be_sent': not any(stops.values()),
            'because': [reason for reason, stop in stops.items() if stop],
        },
        'waiting': {
            **_summary(waits),
            'reasons': {
                BEFORE_PAIRING: _summary(early),
                NOT_CONFIRMED: _summary(unconfirmed),
            },
            'due_for_manual_review': sum(row.get('pairing_review') is True for row in unconfirmed),
        },
        'on_hold': on_hold,
        'unclear': unclear,
        'without_speech': len(stored) - len(waits),
        'erased': len(kept) - len(stored),
        'account_deletion_pending': deletion,
    }
