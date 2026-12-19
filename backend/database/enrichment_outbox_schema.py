"""Document keys and the account-erasure handle shared by enrichment producers and the wipe."""

import hashlib
from typing import Any

from utils.enrichment.receipts import first_summary_receipt_expiry

ENRICHMENT_OUTBOX_COLLECTION = 'sync_reprocess_outbox'
RECEIPT_OWNER_FIELD = 'receipt_owner_key'


def key(uid: str, conversation_id: str) -> str:
    return hashlib.sha256(f'{uid}\0{conversation_id}'.encode()).hexdigest()


def receipt_owner_key(uid: str) -> str:
    return hashlib.sha256(f'enrichment-receipt-owner\0{uid}'.encode()).hexdigest()


def summary_receipt_fields(row: dict[str, Any], now: float) -> dict[str, Any]:
    # Keep the first-summary receipt for future revisions and retain an erasure
    # handle that works after the conversation and user documents are gone.
    settled: dict[str, Any] = {
        'expires_at': first_summary_receipt_expiry(now),
        RECEIPT_OWNER_FIELD: receipt_owner_key(row['uid']),
        'summary_seen': True,
        'dormant': True,
        'due_at': None,
        'lease_until': 0,
        'uid': None,
        'conversation_id': None,
        'language': None,
        'dispatch': None,
        'summary_repair': False,
        'summary_expected_revision': None,
    }
    if 'record_notes_producers' in row:
        settled['record_notes_producers'] = {}
    return settled
