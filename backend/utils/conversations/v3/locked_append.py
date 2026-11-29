"""Late speech into a locked row: a continuation row takes it when the grown row would not store.

A locked row owns late lines through its claims, containment or an owner End's reach, and main appends them
with no size check, so a large late recording can push the row past Firestore's limits and park the pass.
Here the grown row is encoded with the commit codec first. Over ``FIELD_LIMIT`` or ``DOCUMENT_LIMIT`` the
locked row keeps exactly the lines it published (and their claims), and the late lines go to a new
continuation row that owns only them. A late append that fits is written exactly as main writes it.
"""

import logging

from database.conversations_v3_row_codec import encode_row
from utils.conversations import speaker_grouping_storage
from utils.conversations.v3 import planner
from utils.firestore_document_size import estimate_firestore_document_bytes

logger = logging.getLogger(__name__)

# Below Firestore's 1,048,487-byte property and 1 MiB document, with room for what the commit stamps afterwards.
FIELD_LIMIT = 768 * 1024
DOCUMENT_LIMIT = 900 * 1024
# Transient (``_v3_``): a window of late lines split off a locked row; it never time-matches a prior.
CONTINUATION_FIELD = '_v3_late_continuation'


def split(window, prior):
    """(lines ``prior`` published, late lines) of a window planned onto locked ``prior``."""
    keys = planner._segment_keys(prior)  # pyright: ignore[reportPrivateUsage]
    held, late = [], []
    for line in window['lines']:
        (held if planner._holds_line(prior, line, keys) else late).append(line)  # pyright: ignore[reportPrivateUsage]
    return held, late


def overflows(uid, row, prior):
    """Whether ``row`` (locked ``prior`` with late lines) encodes past the limits; a failed encode counts as over."""
    try:
        with speaker_grouping_storage.quiet():
            encoded = encode_row(uid, row, prior, allow_offload=False)
        field = estimate_firestore_document_bytes({'transcript_segments': encoded.get('transcript_segments')}, None)
        document = estimate_firestore_document_bytes(encoded, f"users/{uid}/conversations/{row['id']}")
    except Exception:
        field = document = -1
    over = field < 0 or field > FIELD_LIMIT or document > DOCUMENT_LIMIT
    if over:
        logger.info(
            'event=v3_locked_late_append outcome=continuation field_bytes=%d doc_bytes=%d',
            max(field, 0),
            max(document, 0),
        )
    return over


def continuation(window, late):
    """A finished window of only the late lines, planned as a new row."""
    result = {
        **window,
        'lines': late,
        'finished': True,
        'manual_end': False,
        'native_manual_end': False,
        '_held_provisional': False,
        '_defer_lock': False,
        CONTINUATION_FIELD: True,
    }
    result.pop('existing_id', None)
    return result
