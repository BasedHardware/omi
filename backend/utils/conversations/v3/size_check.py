"""Every planned v3 row is sized with the commit codec before it is written, and written as exactly those bytes.

The planner cuts on an estimate (``planner.TRANSCRIPT_BUDGET``) that over-counts ordinary speech several times,
plus a speaker-evidence budget. Near-incompressible text can still store larger than the estimate implies, so
``_plan_projection`` checks every row it built: a stretch with a row over ``FIELD_LIMIT`` or ``DOCUMENT_LIMIT``
(or one that fails to encode) is planned again with ``planner.MAIN_TRANSCRIPT_BUDGET``. That fallback never
shrinks a published row: a stored row spanning one of its cuts is planned as locked at its stored extent
(``pinned``, main's locked-run rule), and the cut lands after it. A row that passes carries its encoding
(``CHECKED_ENCODING``) and ``commit_projection`` writes exactly those bytes on every attempt.
"""

import logging

from database.conversations_v3_row_codec import CHECKED_ENCODING, encode_row
from utils.conversations.v3 import planner
from utils.firestore_document_size import estimate_firestore_document_bytes

logger = logging.getLogger(__name__)

# Below Firestore's 1,048,487-byte property and 1 MiB document, with room for what the commit stamps afterwards.
FIELD_LIMIT = 768 * 1024
DOCUMENT_LIMIT = 900 * 1024
# Planning passes per reconcile: published-row locks and fallback stretches only grow, so this bounds both.
ATTEMPTS = 4


def sizes(uid, row, prior):
    """(encoded document, ``transcript_segments`` bytes, document bytes) of ``row`` under the commit codec."""
    encoded = encode_row(uid, row, prior, allow_offload=False)
    field = estimate_firestore_document_bytes({'transcript_segments': encoded.get('transcript_segments')}, None)
    return encoded, field, estimate_firestore_document_bytes(encoded, f"users/{uid}/conversations/{row['id']}")


def fits(field, document):
    return 0 <= field <= FIELD_LIMIT and 0 <= document <= DOCUMENT_LIMIT


def check(uid, rows, existing):
    """Stretch keys with a row that would not store; every row that stores gets its checked encoding."""
    over = set()
    for row in rows:
        row.pop(CHECKED_ENCODING, None)
        if row.get('deleted'):
            continue
        try:
            encoded, field, document = sizes(uid, row, existing.get(row['id']))
        except Exception:
            encoded, field, document = None, -1, -1
        if encoded is None or not fits(field, document):
            logger.info(
                'event=v3_transcript_size_check outcome=fallback field_bytes=%d doc_bytes=%d',
                max(field, 0),
                max(document, 0),
            )
            if row.get(planner.STRETCH_FIELD) is not None:
                over.add(row[planner.STRETCH_FIELD])
            continue
        row[CHECKED_ENCODING] = encoded
    return over


def protected_cuts(groups, cuts, fallback):
    """The cuts a published row must not straddle: evidence cuts, and size cuts in fallback stretches."""
    size_cuts, evidence_cuts = cuts
    stretch = {planner.line_key(line): planner.stretch_key(group) for group in groups for line in group['lines']}
    return evidence_cuts | {key for key in size_cuts if stretch.get(key) in fallback}


def pinned(groups, cuts, ownership):
    """Ids of stored, undeleted, unlocked rows that own lines on both sides of one of ``cuts``."""
    ids = set()
    for group in groups:
        lines = group['lines']
        owners = None
        for index, line in enumerate(lines):
            if index == 0 or planner.line_key(line) not in cuts:
                continue
            if owners is None:
                owners = [ownership.owner_of(each) for each in lines]
            before = {row['id'] for row in owners[:index] if row is not None and not row.get('deleted')}
            ids |= before & {row['id'] for row in owners[index:] if row is not None}
    return ids - ownership.locked_ids
