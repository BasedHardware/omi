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
from models.pre_pairing_quarantine import (
    QUARANTINE_FIELD,
    QUARANTINE_HOLD_FIELD,
    QUARANTINE_REASON,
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
_FIELDS = [
    *_MARKS,
    *_SINCE,
    'home_hidden_reason',
    'pairing_review',
    QUARANTINE_HOLD_FIELD,
    'deleted',
    'discarded',
    'sync_merged_into',
    'v3_derived',
    'v3_audio_erased',
    'v3_audio_purge_pending',
]
_BATCH = 100


def _marked(account: Any) -> dict[str, dict[str, Any]]:
    rows = account.collection('conversations')
    filters = [FieldFilter(field, '==', value) for field, value in _MARKS.items()]
    filters += [FieldFilter('home_hidden_reason', '==', reason) for reason in _HIDDEN_REASONS]
    return {row.id: row.to_dict() or {} for each in filters for row in rows.where(filter=each).select(_FIELDS).stream()}


def _deleted(client: Any, account: Any, ids: list[str]) -> set[str]:
    refs = [account.collection('deleted_conversations').document(rid) for rid in ids]
    return {
        marker.id
        for start in range(0, len(refs), _BATCH)
        for marker in client.get_all(refs[start : start + _BATCH], field_paths=['conversation_id'])
        if marker.exists
    }


def _summary(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    found = [next((when for field in _SINCE if (when := utc_datetime(row.get(field)))), None) for row in rows]
    known = [when for when in found if when]
    return {'recordings': len(found), 'since': min(known).date().isoformat() if known else None}


def waiting(client: Any, account: Any) -> dict[str, Any]:
    """The part of ``early-recordings status`` that answers "is something of mine missing?"."""
    marked = {
        rid: row
        for rid, row in _marked(account).items()
        if not any(row.get(field) for field in ('v3_derived', 'deleted', 'sync_merged_into'))
    }
    gone = _deleted(client, account, sorted(marked))
    kept = [row for rid, row in marked.items() if rid not in gone]
    stored = [row for row in kept if not (row.get('v3_audio_erased') or row.get('v3_audio_purge_pending'))]
    waits = [row for row in stored if not row.get('discarded')]
    early = [row for row in waits if is_pre_pairing_quarantined(row)]
    unconfirmed = [row for row in waits if not is_pre_pairing_quarantined(row)]
    on_hold = sum(row.get(QUARANTINE_HOLD_FIELD) is True for row in waits)
    hold = legal_holds.read_legal_hold(account.id, firestore_client=client)
    deletion = account_deletion_document(account.id, firestore_client=client).get().exists
    # The approved reply says that an owner's recording appears by itself. An early one only appears when Support
    # opens it.
    stops = {
        'nothing is waiting': not waits,
        'account deletion is pending': deletion,
        'a legal hold exists': bool(on_hold or (hold and hold.get('active') is True)),
        'the sound of a recording is erased': len(kept) > len(stored),
        'a recording is from before the first pairing': bool(early),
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
            'on_hold': on_hold,
        },
        'without_speech': len(stored) - len(waits),
        'erased': len(kept) - len(stored),
        'account_deletion_pending': deletion,
    }
