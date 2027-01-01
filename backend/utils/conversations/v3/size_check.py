"""Every planned v3 row is validated on the exact bytes the commit will write, and written as those bytes.

``prepare`` encodes a row as the commit stages it (codec, settle stamp, Firestore's storage-size rules) and reads
back every line's speaker placement; a codec fault is retried once and never cached. A planned row past the soft
limits or losing evidence plans its stretch with ``planner.MAIN_TRANSCRIPT_BUDGET``, never shrinking a published
row (``pinned``). Only bytes that pass are carried (``CHECKED_ENCODING``). A published row whose rebuild still
passes a hard limit is not kept at its stored extent: an unlocked one is cut by main's budget, as main would cut it; a
locked one can publish as multipart when admitted. If that first conversion cannot fit, the original
document-size refusal still identifies the row for quarantine.
"""

import logging
from copy import deepcopy
from datetime import datetime, timezone

from config.sync_playback_audio_files import pack_spans_enabled
from database import conversations, transcript_multipart
from database.record_projection_rebuild import verified_packing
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
from utils.conversations.v3 import Conflict, planner

logger = logging.getLogger(__name__)

# A planned row past these is planned again with main's budget (headroom for later late speech).
FIELD_LIMIT = 768 * 1024
DOCUMENT_LIMIT = 900 * 1024
__all__ = ['HARD_DOCUMENT_LIMIT', 'HARD_FIELD_LIMIT']
# Planning passes per reconcile: published-row locks and fallback stretches only grow.
ATTEMPTS = 5


def sizes(uid, row, prior):
    """(encoded document, largest field value bytes, document bytes) of ``row`` as the commit stages it: the commit
    codec, then the settle stamp ``commit_projection`` adds (as configured for ``uid``), measured by Firestore's
    storage-size rules (``staged_sizes``, the same measure as the commit's own guard)."""
    encoded = encode_row(uid, row, prior, allow_offload=False)
    original = _measure(uid, row, prior, encoded)
    files = encoded.get('audio_files')
    if original[2] <= DOCUMENT_LIMIT or not files:
        return original
    # Rebuilding an already compact card must still work after the writer is switched off.
    if not pack_spans_enabled() and not any(
        isinstance(f.get('chunk_spans'), str) for f in (prior or {}).get('audio_files') or ()
    ):
        return original
    packed = verified_packing(files)
    if packed is None:
        raise Conflict('recording_decode_unavailable')
    candidate = _measure(uid, row, prior, {**encoded, 'audio_files': packed})
    return candidate if candidate[2] < original[2] else original


def _measure(uid, row, prior, encoded):
    staged = terminal_settled.stamp(
        prior or {}, dict(encoded), now=datetime.now(timezone.utc), enabled=terminal_settled.serving(uid)
    )
    field, document = staged_sizes(staged, f"users/{uid}/conversations/{row['id']}")
    if prior and (receipt_bytes := prior.get('_v3_task_receipt_bytes')):
        field = max(field, receipt_bytes)
        document += len('action_item_refresh') + 1 + receipt_bytes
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
            except Conflict:
                raise  # Never fall through to an unchecked write after a packing mismatch.
            except Exception:
                continue
            kept, read_failed = evidence_kept(uid, row, encoded)
        failed = read_failed or bool(seen.failures)
        result = encoded, field, document, kept, failed, seen
        if not failed:
            return result
    return result


def _compact_inline(uid, row, prior, encoded):
    """Retry only an otherwise refused inline card. Keep the original protected speaker sidecars."""
    if (
        encoded.get('transcript_segments_compressed') is not True
        or row.get('transcript_parts_present')
        or prior.get('transcript_parts_present')
        or transcript_multipart.PRIOR_FIELD in prior
        or any(item.get('visibility') in ('shared', 'public') for item in (prior, row))
        or transcript_multipart.has_recurring_links(row)
    ):
        return None
    packed = conversations.compact_inline_transcript(
        uid, encoded.get('transcript_segments'), encoded.get('data_protection_level', 'standard')
    )
    if packed is None:
        return None
    candidate = {**encoded, 'transcript_segments': packed}
    _, field, document = _measure(uid, row, prior, candidate)
    if not storable(field, document):
        return None
    logger.info('event=v3_transcript_size_check outcome=compact_inline doc_bytes=%d', document)
    return candidate, field, document


def check(uid, rows, existing, *, multipart=False):
    """(stretch keys to plan again with main's budget, ids of rows past a hard limit). Every row whose exact bytes are
    storable and keep every speaker placement carries them."""
    over, hard = set(), set()
    for row in rows:
        row.pop(CHECKED_ENCODING, None)
        row.pop(transcript_multipart.EVIDENCE_OVERFLOW, None)
        row.pop(transcript_multipart.DOCUMENT_OVERFLOW, None)
        if row.get('deleted'):
            continue
        prior = existing.get(row['id'])
        row.pop(SUPPRESSED, None)
        chosen, expected = row.pop(CHOICE, None) or ((), set())
        encoded, field, document, kept, failed, seen = prepare(uid, row, prior)
        locked = prior is not None and not planner.is_unlocked(prior)
        if multipart and not failed:
            if not kept:
                row[transcript_multipart.EVIDENCE_OVERFLOW] = True
            elif (
                locked
                and document > HARD_DOCUMENT_LIMIT
                and not transcript_multipart.should_partition(row, prior, encoded)
            ):
                # Only a first conversion triggered by the whole document needs the original refusal
                # if the split fails. Existing multipart and evidence-driven writes keep their own gates.
                row[transcript_multipart.DOCUMENT_OVERFLOW] = (field, document)
        if multipart and encoded is not None and transcript_multipart.should_partition(row, prior, encoded):
            # Part encoding verifies placement before commit. Inline rows
            # still use the ordinary readback and fallback below.
            row[CHECKED_ENCODING] = encoded
            continue
        # Keep normal cuts, published extents and multipart admission unchanged. Only the final
        # size check may rescue a locked inline row that would otherwise block the owner's queue.
        if (
            locked
            and not multipart
            and not chosen
            and kept
            and not failed
            and field <= HARD_FIELD_LIMIT
            and HARD_DOCUMENT_LIMIT < document < HARD_DOCUMENT_LIMIT + field
        ):
            smaller = _compact_inline(uid, row, prior, encoded)
            if smaller is not None:
                encoded, field, document = smaller
        if chosen and encoded is not None and not failed and storable(field, document):
            if not expected <= (placed(uid, row, encoded) or set()):
                # The bytes lost a placement the choice expected: the chosen evidence comes off, checked once more.
                for segment in row.get('transcript_segments') or []:
                    if segment.get('id') in chosen:
                        strip_grouping_internal_fields(segment)
                encoded, field, document, kept, failed, seen = prepare(uid, row, prior)
        # A locked row appends as main, whose codec may drop evidence past capacity: its probed bytes are written.
        if encoded is not None and (kept or locked) and not failed and storable(field, document):
            row[CHECKED_ENCODING] = encoded
            row[SUPPRESSED] = seen.suppressed if seen else []
        elif encoded is not None and not storable(field, document):
            hard.add(row['id'])  # even with a readback fault: the commit's guard refuses these bytes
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
