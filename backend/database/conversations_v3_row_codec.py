"""The stored document ``commit_projection`` writes for a planned v3 row, and its size before writing.

One codec for the commit and the planner's size check, so a gate-widened row is sized as exactly the
bytes that would be written.
"""

from datetime import datetime

from database import conversations, home_visibility_index
from utils.conversations import speaker_grouping_storage
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, OPEN_LOOP_EXTRACTIONS_FIELD


def encode_row(uid, row, prior=None, *, allow_offload=True):
    """The stored document ``commit_projection`` writes for a planned row (``prior``: its stored copy)."""
    clean = {k: v for k, v in row.items() if not k.startswith('_v3_') and k != 'updated_at'}
    # A prior row carries its stored open-loop extractions as the protected blob (the read
    # path never decodes them); the codec accepts only the decoded object.
    blob = clean.pop(OPEN_LOOP_EXTRACTIONS_FIELD, None)
    marker = clean.pop(OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, None)
    level = clean.get('data_protection_level') or 'standard'
    encoded = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage] -- reuse the authoritative encryption codec
        clean, uid, level, allow_offload=allow_offload
    )
    if blob:
        prior_level = (prior or {}).get('data_protection_level') or 'standard'
        if marker and prior_level == level:
            encoded[OPEN_LOOP_EXTRACTIONS_FIELD] = blob
            encoded[OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD] = marker
        else:
            retained = conversations.decode_open_loop_extractions(uid, blob, bool(marker))
            encoded.update(
                conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage]
                    {OPEN_LOOP_EXTRACTIONS_FIELD: retained}, uid, level
                )
            )
    return home_visibility_index.stamp(encoded)


def _firestore_bytes(value):
    # Firestore's storage size: strings are UTF-8 + 1, numbers and timestamps 8, maps count their keys.
    if value is None or isinstance(value, bool):
        return 1
    if isinstance(value, (int, float, datetime)):
        return 8
    if isinstance(value, bytes):
        return len(value)
    if isinstance(value, str):
        return len(value.encode()) + 1
    if isinstance(value, dict):
        return sum(len(str(key).encode()) + 1 + _firestore_bytes(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return sum(map(_firestore_bytes, value))
    return len(str(value).encode()) + 1


# Document name, the 32-byte document overhead and fields the commit stamps afterwards.
DOCUMENT_SLACK_BYTES = 4 * 1024


def stored_size(uid, row, prior=None):
    """(``transcript_segments`` bytes, upper document bytes) of ``row`` written by ``commit_projection``.

    The commit's own codec with the transcript kept inline (an offload only shrinks it) and no fallback
    telemetry (the commit reports its own). Sidecar ciphertext and expiries differ per encode by a few bytes.
    """
    with speaker_grouping_storage.quiet():
        encoded = encode_row(uid, row, prior, allow_offload=False)
    return _firestore_bytes(encoded.get('transcript_segments')), _firestore_bytes(encoded) + DOCUMENT_SLACK_BYTES
