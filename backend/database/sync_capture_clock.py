"""Immutable future-clock offsets in the existing sync-assignment metadata."""

import math
from typing import Any

from firebase_admin import auth
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config.refactor_modes import default_on
from database._client import get_firestore_client

ANCHOR_PREFIX = 'capture-clock-'
# '.' (0x2E) is the code point right after '-' (0x2D), so [ANCHOR_PREFIX, this)
# is exactly the document IDs that start with ANCHOR_PREFIX.
_ANCHOR_PREFIX_END = 'capture-clock.'
# SCA-6365 kill switch. false restores the per-scope BatchGet for every upload.
PREFIX_PROBE_KILL_SWITCH_ENV = 'CAPTURE_CLOCK_PREFIX_PROBE_ENABLED'


def prefix_probe_enabled() -> bool:
    return default_on(PREFIX_PROBE_KILL_SWITCH_ENV)


class CaptureClockRangeError(ValueError):
    """The fixed mapping would place source audio before its owner's account."""


def account_created_at(uid: str) -> float:
    value = auth.get_user(uid).user_metadata.creation_timestamp
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError('account creation time unavailable')
    return value / 1000


def frozen_offset(
    uid: str,
    scope: str,
    raw_end: float,
    received_at: float,
    *,
    raw_start: float,
    lower_bound: float,
    firestore_client: Any = None,
) -> float:
    client = firestore_client or get_firestore_client()
    ref = client.collection('users').document(uid).collection('sync_assignment').document(f'{ANCHOR_PREFIX}{scope}')

    @firestore.transactional
    def anchor(transaction):
        row = ref.get(transaction=transaction).to_dict()
        if row is not None:
            offset = row.get('offset')
            if row.get('version') != 1 or type(offset) not in (int, float) or not math.isfinite(offset):
                raise ValueError('invalid retained capture-clock anchor')
        else:
            offset = raw_end - received_at
        if raw_start - offset < lower_bound:
            raise CaptureClockRangeError('mapped capture predates account')
        if row is None:
            transaction.set(ref, {'version': 1, 'offset': offset, 'raw_end': raw_end, 'received_at': received_at})
        return float(offset)

    return anchor(client.transaction())


def _anchor_probe(collection: Any) -> Any:
    return (
        collection.where(filter=FieldFilter('__name__', '>=', collection.document(ANCHOR_PREFIX)))
        .where(filter=FieldFilter('__name__', '<', collection.document(_ANCHOR_PREFIX_END)))
        .limit(1)
    )


def has_anchor(uid: str) -> bool:
    """Whether this owner has any retained anchor, by the same probe ``retained_offsets`` runs first."""
    collection = get_firestore_client().collection('users').document(uid).collection('sync_assignment')
    return bool(_anchor_probe(collection).get())


def retained_offsets(uid: str, scopes: list[str]) -> dict[str, float]:
    """Read immutable provenance before a source's filename can appear ordinary."""
    if not scopes:
        return {}
    client = get_firestore_client()
    collection = client.collection('users').document(uid).collection('sync_assignment')
    if prefix_probe_enabled():
        # Nearly every owner has no anchor, and each missing document in the
        # BatchGet below bills a NOT_FOUND read. One keys range query bills one
        # read whether or not it matches. Document-ID bounds must be references:
        # Firestore rejects a bare string (``__key__ filter value must be a Key``).
        # Non-transactional and strongly consistent like the BatchGet, so an
        # empty probe is the same answer the BatchGet would give at that instant.
        if not _anchor_probe(collection).get():
            return {}
    refs = [collection.document(f'{ANCHOR_PREFIX}{scope}') for scope in set(scopes)]
    offsets = {}
    # One bounded BatchGet for the upload, including missing-document snapshots.
    for snapshot in client.get_all(refs):
        row = snapshot.to_dict()
        if row is None:
            continue
        offset = row.get('offset')
        if row.get('version') != 1 or type(offset) not in (int, float) or not math.isfinite(offset):
            raise ValueError('invalid retained capture-clock anchor')
        offsets[snapshot.reference.id.removeprefix(ANCHOR_PREFIX)] = float(offset)
    return offsets
