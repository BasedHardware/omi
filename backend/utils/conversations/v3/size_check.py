"""Every planned v3 row is validated on the exact bytes the commit will write, and written as those bytes.

``prepare`` encodes a row as the commit stages it (codec, settle stamp, Firestore's storage-size rules) and reads
back every line's speaker placement; a codec fault is retried once and never cached. A planned row past the soft
limits plans its stretch with ``planner.MAIN_TRANSCRIPT_BUDGET``, never shrinking a published row (``pinned``). A row
within them and the bounded readers' limits that loses evidence to the codec's capacity is written whole with those
bytes, as main's writer would write them (placements degrade to the timing markers), at its stored revision when
those bytes read back the stored lines. Only bytes that pass are carried (``CHECKED_ENCODING``). A published
row whose rebuild still passes a hard limit is not kept at its stored extent: an unlocked one is cut by main's budget,
as main would cut it; a locked one is refused by ``guard_staged`` before it is sent and the pass parks, as on main.
"""

import logging
import threading
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from database import conversations
from database.conversations_v3_row_codec import (
    CHECKED_ENCODING,
    HARD_DOCUMENT_LIMIT,
    SUPPRESSED,
    HARD_FIELD_LIMIT,
    encode_row,
    staged_sizes,
)
from models.transcript_segment import strip_grouping_internal_fields
from utils.conversations import speaker_grouping_storage, terminal_settled
from utils.conversations.v3 import live_tail, planner, policy

logger = logging.getLogger(__name__)

# A planned row past these is planned again with main's budget (headroom for later late speech).
FIELD_LIMIT = 768 * 1024
DOCUMENT_LIMIT = 900 * 1024
__all__ = ['HARD_DOCUMENT_LIMIT', 'HARD_FIELD_LIMIT']
# An evidence-degraded row is kept whole only within this share of the bounded transcript reader's limits: the share
# the soft limits leave under the hard ones, as headroom for late speech a locked row appends (as main) in its claims.
BOUNDED_SHARE = 0.75
# Persisted on a card kept whole that way. Late speech that would take it past the bounded reader's limits goes to a
# continuation (v3/locked_append), so no such card outgrows main's bounded transcript reader.
KEPT_WHOLE_FIELD = 'v3_kept_whole_degraded'
# Planning passes per reconcile: published-row locks and fallback stretches only grow.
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


# Transient: (segment ids, line indices) a locked row's late-line evidence choice (v3/locked_append.choose) gave
# their own placement back for, and the placements it expects the bytes to keep.
CHOICE = '_v3_evidence_choice'


def _placement(segment):
    speaker = segment.get('provider_speaker') if isinstance(segment, dict) else None
    if not isinstance(speaker, dict):
        return None
    return tuple(speaker.get(field) for field in ('provider', 'scope', 'id', 'timing_store'))


def _read_back(uid, encoded):
    """The encoded transcript decoded and revealed as a reader sees it, or None on a codec fault."""
    try:
        stored = deepcopy(
            conversations.decode_transcript_segments_blob(
                uid, encoded.get('transcript_segments'), bool(encoded.get('transcript_segments_compressed'))
            )
        )
        return stored if speaker_grouping_storage.reveal_segments(stored, uid, report_rejection=False) else None
    except Exception:
        return None


def evidence_kept(uid, row, encoded):
    """(kept, read failed): whether the encoded bytes read back, line for line, every speaker placement the built
    row carries, and whether reading them back failed (decode, decryption or authentication: a codec fault)."""
    expected = [_placement(segment) for segment in row.get('transcript_segments') or []]
    stored = _read_back(uid, encoded)
    if stored is None:
        return False, True
    kept = len(stored) == len(expected) and all(
        want is None or want == _placement(got) for want, got in zip(expected, stored)
    )
    return kept, False


def placement(segment):
    return _placement(segment)


def placed(uid, row, encoded):
    """Indices of the row's lines whose speaker placement the encoded bytes read back (None on a codec fault)."""
    stored = _read_back(uid, encoded)
    if stored is None:
        return None
    segments = row.get('transcript_segments') or []
    if len(stored) != len(segments):
        return set()
    pairs = enumerate(zip(segments, stored))
    return {i for i, (want, got) in pairs if _placement(want) is not None and _placement(want) == _placement(got)}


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


def bounded(uid, encoded, share=BOUNDED_SHARE):
    """Whether the bounded transcript reader (shared chat, v3 write equality) accepts the encoded transcript within
    ``share`` of its limits: ``BOUNDED_SHARE`` (the soft limits' headroom) to keep a degraded row whole, 1.0 (the reader
    itself) for late speech into one (v3/locked_append)."""
    try:
        conversations._decode_public_transcript_segments_bounded(  # pyright: ignore[reportPrivateUsage]
            uid,
            encoded.get('transcript_segments'),
            compressed=encoded.get('transcript_segments_compressed') is True,
            max_stored_bytes=int(share * getattr(conversations, '_PUBLIC_TRANSCRIPT_MAX_STORED_BYTES')),
            max_decoded_bytes=int(share * getattr(conversations, '_PUBLIC_TRANSCRIPT_MAX_DECODED_BYTES')),
            max_segments=int(share * getattr(conversations, '_PUBLIC_TRANSCRIPT_MAX_SEGMENTS')),
            retain_anchors=True,
        )
    except Exception:
        return False
    return True


_probing = threading.local()


class _QuietProbe(logging.Filter):
    """Drops planner log lines (split events) a probe of main's cut makes on its own thread: it is not a plan."""

    def filter(self, record):
        return not getattr(_probing, 'on', False)


planner.logger.addFilter(_QuietProbe())


def main_keeps_more(uid, row, encoded):
    """Whether main's cut of this row's lines (its budget and the evidence budget) keeps more speaker placements than
    the whole row's bytes: the sidecar codec keeps them only up to its capacity per row, so smaller rows can."""
    whole = len(placed(uid, row, encoded) or ())
    origin = row['started_at']
    lines = [
        {
            'start': origin + timedelta(seconds=float(segment.get('start') or 0)),
            'end': origin + timedelta(seconds=float(segment.get('end') or 0)),
            'conversation_id': row['id'],
            'segment': segment,
        }
        for segment in row.get('transcript_segments') or []
    ]
    _probing.on = True
    try:
        parts = planner._capped(lines, size_cap=True, budget=planner.MAIN_TRANSCRIPT_BUDGET)  # pyright: ignore
    finally:
        _probing.on = False
    if len(parts) < 2:
        return False
    kept = 0
    for index, part in enumerate(parts):
        piece = {**row, 'id': f"{row['id']}:{index}", 'transcript_segments': [line['segment'] for line in part]}
        piece_encoded, _, _, _, failed, _ = prepare(uid, piece, None)
        if piece_encoded is None or failed:
            return False  # unknown: the whole row's bytes stand
        kept += len(placed(uid, piece, piece_encoded) or ())
        if kept > whole:
            return True
    return False


def keep_revision(uid, row, prior, encoded):
    """A degraded row's built lines carry evidence its bytes drop, so the planner's comparison with the stored lines
    always differs. When the bytes read back exactly the stored lines (and the native binding is unchanged), the
    content did not change: the prior's revision and its dependent absorbed mark stand."""
    revision = (prior or {}).get('sync_content_revision')
    if not prior or row.get('sync_content_revision') != int(revision or 0) + 1:
        return
    if row.get(policy.NATIVE_MANUAL_BINDING) != prior.get(policy.NATIVE_MANUAL_BINDING):
        return
    if _read_back(uid, encoded) != prior.get('transcript_segments'):
        return
    for target in (row, encoded):
        target['sync_content_revision'] = revision
        if live_tail.ABSORBED_FIELD in prior:
            target[live_tail.ABSORBED_FIELD] = prior[live_tail.ABSORBED_FIELD]
        else:
            target.pop(live_tail.ABSORBED_FIELD, None)


def check(uid, rows, existing):
    """(stretch keys to plan again with main's budget, ids of rows past a hard limit). Every row whose exact bytes are
    storable and keep every speaker placement, or are within the soft limits and ``bounded`` and keep at least the
    placements main's cut would, carries them."""
    over, hard = set(), set()
    for row in rows:
        row.pop(CHECKED_ENCODING, None)
        if row.get('deleted'):
            continue
        prior = existing.get(row['id'])
        row.pop(SUPPRESSED, None)
        chosen, expected = row.pop(CHOICE, None) or ((), set())
        encoded, field, document, kept, failed, seen = prepare(uid, row, prior)
        if chosen and encoded is not None and not failed and storable(field, document):
            if not expected <= (placed(uid, row, encoded) or set()):
                # The bytes lost a placement the choice expected: the chosen evidence comes off, checked once more.
                for segment in row.get('transcript_segments') or []:
                    if segment.get('id') in chosen:
                        strip_grouping_internal_fields(segment)
                encoded, field, document, kept, failed, seen = prepare(uid, row, prior)
        locked = prior is not None and not planner.is_unlocked(prior)
        lost = encoded is not None and not kept and not failed
        # A capacity loss within the soft limits and the bounded readers' limits keeps the row whole with main's
        # writer bytes: re-cutting it at main's budget only splits it (the evidence stays lost).
        degraded = lost and not locked and fits(field, document) and bounded(uid, encoded)
        degraded = degraded and not main_keeps_more(uid, row, encoded)
        # A locked row appends as main, whose codec may drop evidence past capacity: its probed bytes are written.
        if encoded is not None and (kept or locked or degraded) and not failed and storable(field, document):
            row[CHECKED_ENCODING] = encoded
            row[SUPPRESSED] = seen.suppressed if seen else []
            if degraded:
                row[KEPT_WHOLE_FIELD] = encoded[KEPT_WHOLE_FIELD] = True
                keep_revision(uid, row, prior, encoded)
                logger.info(
                    'event=v3_transcript_size_check outcome=evidence_degraded field_bytes=%d doc_bytes=%d',
                    field,
                    document,
                )
        elif encoded is not None and not storable(field, document):
            hard.add(row['id'])  # even with a readback fault: the commit's guard refuses these bytes
        # A codec that keeps failing is left to the normal writer (main's path); only a capacity loss or a size
        # past the soft limits replans the stretch.
        if not locked and (lost and not degraded or (encoded is not None and not fits(field, document))):
            logger.info(
                'event=v3_transcript_size_check outcome=fallback field_bytes=%d doc_bytes=%d evidence_kept=%s',
                max(field, 0),
                max(document, 0),
                kept,
            )
            if row.get(planner.STRETCH_FIELD) is not None:
                over.add(row[planner.STRETCH_FIELD])
    return over, hard


def protected_cuts(groups, cuts, fallback):
    """The cuts a published row must not straddle: evidence cuts, and size cuts in fallback stretches."""
    size_cuts, evidence_cuts = cuts[:2]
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
