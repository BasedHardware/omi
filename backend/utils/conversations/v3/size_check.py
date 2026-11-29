"""Every planned v3 row is sized with the commit codec before it is written, and written as exactly those bytes.

The planner cuts on an estimate (``planner.TRANSCRIPT_BUDGET``) that over-counts ordinary speech several times,
plus a speaker-evidence budget. Near-incompressible text can still store larger than the estimate implies, so
``_plan_projection`` checks every row it built: a stretch with a planned (not locked) row over ``FIELD_LIMIT`` or
``DOCUMENT_LIMIT``, or one that fails to encode, is planned again with ``planner.MAIN_TRANSCRIPT_BUDGET``. That
fallback never shrinks a published row: a stored row spanning one of its cuts is planned as locked at its stored
extent (``pinned``, main's locked-run rule), and the cut lands after it. Every row that fits Firestore's hard
limits (``HARD_FIELD_LIMIT``, ``HARD_DOCUMENT_LIMIT``, with the stamp the commit adds) carries its final encoding
(``CHECKED_ENCODING``), and ``commit_projection`` writes exactly those bytes on every attempt.
"""

import logging

from datetime import datetime, timezone

from database.conversations_v3_row_codec import CHECKED_ENCODING, encode_row
from utils.conversations import terminal_settled
from utils.conversations.v3 import planner
from utils.firestore_document_size import estimate_firestore_document_bytes

logger = logging.getLogger(__name__)

# A planned row past these is planned again with main's budget (headroom for later late speech).
FIELD_LIMIT = 768 * 1024
DOCUMENT_LIMIT = 900 * 1024
# Firestore's hard limits: a 1,048,487-byte property and a 1 MiB document.
HARD_FIELD_LIMIT = 1_048_487
HARD_DOCUMENT_LIMIT = 1024 * 1024
# Planning passes per reconcile: published-row locks and fallback stretches only grow, so this bounds both.
ATTEMPTS = 4


def sizes(uid, row, prior):
    """(encoded document, ``transcript_segments`` bytes, document bytes) of ``row`` as the commit writes it: the
    commit codec, plus the settle stamp ``commit_projection`` adds to a row it moves onto completed."""
    encoded = encode_row(uid, row, prior, allow_offload=False)
    field = estimate_firestore_document_bytes({'transcript_segments': encoded.get('transcript_segments')}, None)
    staged = terminal_settled.stamp(prior or {}, dict(encoded), now=datetime.now(timezone.utc), enabled=True)
    return encoded, field, estimate_firestore_document_bytes(staged, f"users/{uid}/conversations/{row['id']}")


def fits(field, document):
    return 0 <= field <= FIELD_LIMIT and 0 <= document <= DOCUMENT_LIMIT


def storable(field, document):
    return 0 <= field <= HARD_FIELD_LIMIT and 0 <= document <= HARD_DOCUMENT_LIMIT


def check(uid, rows, existing):
    """Stretch keys to plan again with main's budget: those with a planned row (not a locked one, which keeps
    main's append) past the soft limits or failing to encode. Every row within the hard limits gets its encoding."""
    over = set()
    for row in rows:
        row.pop(CHECKED_ENCODING, None)
        if row.get('deleted'):
            continue
        prior = existing.get(row['id'])
        try:
            encoded, field, document = sizes(uid, row, prior)
        except Exception:
            encoded, field, document = None, -1, -1
        if encoded is not None and storable(field, document):
            row[CHECKED_ENCODING] = encoded
        locked = prior is not None and not planner.is_unlocked(prior)
        if not locked and (encoded is None or not fits(field, document)):
            logger.info(
                'event=v3_transcript_size_check outcome=fallback field_bytes=%d doc_bytes=%d',
                max(field, 0),
                max(document, 0),
            )
            if row.get(planner.STRETCH_FIELD) is not None:
                over.add(row[planner.STRETCH_FIELD])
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
