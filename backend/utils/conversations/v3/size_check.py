"""Every planned v3 row is validated as it will be stored before it is written, and written as exactly those bytes.

The planner cuts on an estimate (``planner.TRANSCRIPT_BUDGET``) that over-counts ordinary speech several times,
plus a speaker-evidence budget. ``_plan_projection`` then validates every row it built on the exact bytes the
commit would write (``prepare``): the commit codec, the settle stamp the commit adds, Firestore's hard limits
(``HARD_FIELD_LIMIT``, ``HARD_DOCUMENT_LIMIT``) and every line's reader-visible speaker placement, decoded and
revealed from those bytes. A degraded encoding (an unexpected sidecar failure) is retried once and never cached.

- A planned (not locked) row past the soft limits (``FIELD_LIMIT``, ``DOCUMENT_LIMIT``), losing evidence, or
  failing to encode: its stretch is planned again with ``planner.MAIN_TRANSCRIPT_BUDGET``. That fallback never
  shrinks a published row: a stored row spanning one of its cuts is planned as locked at its stored extent
  (``pinned``, main's locked-run rule).
- A row with a stored prior still past a hard limit after that: the prior is frozen, kept exactly as stored with
  its claims, and its new lines go to bounded successor rows (``frozen``, v3/locked_append).
- Only a row whose bytes pass carries them (``CHECKED_ENCODING``); ``commit_projection`` writes exactly those
  bytes, and refuses any staged write past the hard limits before it is sent (``guard_staged``).
"""

import logging
from copy import deepcopy
from datetime import datetime, timezone

from database import conversations
from database.conversations_v3_row_codec import (
    CHECKED_ENCODING,
    HARD_DOCUMENT_LIMIT,
    HARD_FIELD_LIMIT,
    encode_row,
    staged_sizes,
)
from utils.conversations import speaker_grouping_storage, terminal_settled
from utils.conversations.v3 import planner

logger = logging.getLogger(__name__)

# A planned row past these is planned again with main's budget (headroom for later late speech).
FIELD_LIMIT = 768 * 1024
DOCUMENT_LIMIT = 900 * 1024
__all__ = ['HARD_DOCUMENT_LIMIT', 'HARD_FIELD_LIMIT']
# Transient (``_v3_``): the speaker-storage outcomes a carried encoding's quiet encode did not report.
SUPPRESSED = '_v3_suppressed_outcomes'
# Planning passes per reconcile: published-row locks, fallback stretches and frozen rows only grow.
ATTEMPTS = 5


def sizes(uid, row, prior):
    """(encoded document, largest field value bytes, document bytes) of ``row`` as the commit stages it: the commit
    codec, then the settle stamp ``commit_projection`` adds (as configured for ``uid``), measured by Firestore's
    storage-size rules (``staged_sizes``, the same measure as the commit's own guard)."""
    encoded = encode_row(uid, row, prior, allow_offload=False)
    staged = terminal_settled.stamp(
        prior or {}, dict(encoded), now=datetime.now(timezone.utc), enabled=terminal_settled.serving(uid)
    )
    field, document = staged_sizes(staged, f"users/{uid}/conversations/{row['id']}")
    return encoded, field, document


def fits(field, document):
    return 0 <= field <= FIELD_LIMIT and 0 <= document <= DOCUMENT_LIMIT


def storable(field, document):
    return 0 <= field <= HARD_FIELD_LIMIT and 0 <= document <= HARD_DOCUMENT_LIMIT


def _placement(segment):
    speaker = segment.get('provider_speaker') if isinstance(segment, dict) else None
    if not isinstance(speaker, dict):
        return None
    return tuple(speaker.get(field) for field in ('provider', 'scope', 'id', 'timing_store'))


def evidence_kept(uid, row, encoded):
    """(kept, read failed): whether the encoded bytes read back, line for line, every speaker placement the built
    row carries, and whether reading them back failed (decode, decryption or authentication: a codec fault)."""
    expected = [_placement(segment) for segment in row.get('transcript_segments') or []]
    try:
        stored = deepcopy(
            conversations.decode_transcript_segments_blob(
                uid, encoded.get('transcript_segments'), bool(encoded.get('transcript_segments_compressed'))
            )
        )
        if not speaker_grouping_storage.reveal_segments(stored, uid, report_rejection=False):
            return False, True
    except Exception:
        return False, True
    kept = len(stored) == len(expected) and all(
        want is None or want == _placement(got) for want, got in zip(expected, stored)
    )
    return kept, False


def prepare(uid, row, prior):
    """(encoded, field bytes, document bytes, evidence kept, codec failed, quiet record) of ``row``, encoded and read
    back quietly: a probe is not a write, so it reports nothing (``SUPPRESSED`` keeps what the writer would report).

    Any codec fault (an encode exception, an encryption, authentication or readback failure) means the bytes are not
    used and the encode is retried once; ``codec failed`` says the fault persisted, so the normal writer takes the
    row. A capacity loss (placements missing with no fault) is deterministic and is not retried.
    """
    result = None, -1, -1, False, True, None
    for _ in range(2):
        with speaker_grouping_storage.quiet() as seen:
            try:
                encoded, field, document = sizes(uid, row, prior)
            except Exception:
                continue
            kept, read_failed = evidence_kept(uid, row, encoded)
        failed = read_failed or bool(seen.failures)
        result = encoded, field, document, kept, failed, seen
        if not failed:
            return result
    return result


def check(uid, rows, existing):
    """(stretch keys to plan again with main's budget, ids of stored priors whose rows still pass a hard limit).

    Every row whose exact bytes are storable and keep every speaker placement carries them.
    """
    over, hard = set(), set()
    for row in rows:
        row.pop(CHECKED_ENCODING, None)
        if row.get('deleted'):
            continue
        prior = existing.get(row['id'])
        row.pop(SUPPRESSED, None)
        encoded, field, document, kept, failed, seen = prepare(uid, row, prior)
        if encoded is not None and kept and not failed and storable(field, document):
            row[CHECKED_ENCODING] = encoded
            row[SUPPRESSED] = seen.suppressed if seen else []
        locked = prior is not None and not planner.is_unlocked(prior)
        # A codec that keeps failing is left to the normal writer (main's path); only a capacity loss or a size
        # past the soft limits replans the stretch.
        lost = encoded is not None and not kept and not failed
        if not locked and (lost or (encoded is not None and not fits(field, document))):
            logger.info(
                'event=v3_transcript_size_check outcome=fallback field_bytes=%d doc_bytes=%d evidence_kept=%s',
                max(field, 0),
                max(document, 0),
                kept,
            )
            if row.get(planner.STRETCH_FIELD) is not None:
                over.add(row[planner.STRETCH_FIELD])
        if prior is not None and encoded is not None and not storable(field, document):
            hard.add(prior['id'])
    return over, hard


def report(rows):
    """Report, once, what the writer would have for each payload the commit will write as checked."""
    for row in rows:
        suppressed = row.pop(SUPPRESSED, None)
        if suppressed and CHECKED_ENCODING in row:
            seen = speaker_grouping_storage.Quiet()
            seen.suppressed = list(suppressed)
            speaker_grouping_storage.report(seen)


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
