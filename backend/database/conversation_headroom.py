"""Make space for lifecycle patches without changing their indexed fields or revision fences."""

from copy import deepcopy
import os
import re
import zlib

from config.conversations_v3 import (
    conversation_headroom_enabled as enabled,
    multipart_backfill_bound,
    multipart_transcript_write_enabled,
)
from database import transcript_multipart as parts, transcript_part_retirement as retirement, transcript_pointer
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.conversation_effect_fence import require_account_not_erasing
from utils.firestore_document_size import FIRESTORE_MAX_DOCUMENT_BYTES, estimate_firestore_document_bytes

_TARGET = FIRESTORE_MAX_DOCUMENT_BYTES - 32 * 1024
_BINARY = '_omi_binary_zlib_v1'


def check_owner(tx, client, uid):
    marker = account_deletion_document(uid, firestore_client=client).get(transaction=tx)
    if account_deletion_marker_blocks_access(
        marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
    ):
        raise ValueError('conversation owner unavailable')


def guard_owner(tx, client, uid):
    """Every full conversation write reads the owner's deletion marker in its own transaction."""
    if enabled():
        check_owner(tx, client, uid)
    else:
        require_account_not_erasing(tx, client, uid)


def restore_metadata(data):
    """Open only whole opaque fields, with a shared expansion ceiling. Also runs during rollback."""
    data = deepcopy(data)
    remaining = FIRESTORE_MAX_DOCUMENT_BYTES
    for key, value in data.items():
        if not isinstance(value, dict) or value.keys() != {_BINARY}:
            continue
        decoder = zlib.decompressobj()
        raw = decoder.decompress(value[_BINARY], remaining + 1)
        if len(raw) > remaining or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError('invalid compressed conversation metadata')
        remaining -= len(raw)
        data[key] = raw
    return data


def needs_space(row, path):
    return estimate_firestore_document_bytes(row, path) > _TARGET


def make_space(tx, ref, uid, current, patch, *, lane=None):
    """Extend a whole-field patch in the caller's fenced transaction, before its size guard."""
    if lane not in (None, 'builder') or not enabled():
        return
    row = {**current, **patch}
    if not needs_space(row, ref.path) or row.get('deleted') or row.get('is_locked') or multipart_backfill_bound(row):
        return
    # Only owner-reviewed opaque extensions with no raw/index consumers are eligible.
    # Never infer that a byte string is unindexed from its size or compressibility.
    packed_fields = [value for value in row.values() if isinstance(value, dict) and _BINARY in value]
    extensions = os.getenv('CONVERSATION_BINARY_EXTENSIONS', '').split(',') if not packed_fields else ()
    remaining = FIRESTORE_MAX_DOCUMENT_BYTES
    for key in extensions:
        value = row.get(key)
        if not re.fullmatch('[a-zA-Z][a-zA-Z0-9_]*', key) or key == 'transcript_segments':
            continue
        if isinstance(value, bytes) and 32768 <= len(value) <= remaining:
            packed = zlib.compress(value)
            if len(packed) + 128 < len(value):
                remaining -= len(value)
                patch[key] = row[key] = {_BINARY: packed}
                if not needs_space(row, ref.path):
                    return

    raw = row.get('transcript_segments')
    if (
        not isinstance(raw, (bytes, str))
        or not row.get('transcript_segments_compressed')
        or row.get('transcript_parts_present')
        or not multipart_transcript_write_enabled(uid)
    ):
        return
    segments = transcript_pointer.decode_stored_transcript(uid, raw, True, require_decryption=True)
    if not segments or parts.has_recurring_links({'transcript_segments': segments}):
        return
    candidate = parts.prepare_write(
        uid,
        {'id': ref.id, 'transcript_segments': segments, 'data_protection_level': row.get('data_protection_level')},
        {},
        row,
        prepared=True,
    )
    if candidate is None:
        return
    manifest = candidate['manifest']
    live = retirement.live_ids(manifest, cid=ref.id)
    if sum(map(len, candidate['writes'].values())) > 2 * 1024 * 1024:
        raise parts.InvalidMultipartTranscript('conversation promotion exceeds its transaction budget')
    patch.update(transcript_segments=manifest, transcript_parts_present=True)
    patch[retirement.TRACKED_FIELD] = retirement.live_fingerprint(live)
    retirement.Replacement(candidate['writes'], None).stage(tx, ref)


def unexpected_changes(before, current, owned, patch):
    # A fenced promotion can change the physical transcript or binary metadata.
    # Accept only the exact values this batch staged. A later edit still conflicts.
    expected = {key for key, value in patch.items() if key in current and current[key] == value}
    return sorted(
        key
        for key in (before.keys() | current.keys()) - owned - expected
        if (key in current) != (key in before) or current.get(key) != before.get(key)
    )
