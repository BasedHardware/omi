"""Merge-only size cuts: drop a boundary only main's size estimate made, when the merged plan provably stores.

Main's planner cuts wherever its per-line estimate (``planner._transcript_bytes``, uncompressed, several times
the stored size) passes ``TRANSCRIPT_BUDGET``, so ordinary speech is cut mid-conversation. ``_plan_projection``
plans main's windows and records those pure size cuts (``planner.windows(size_cuts=...)``). A stored row that
owns lines on both sides of one of them is a row an earlier pass merged (``pinned``): it is planned as locked
at its stored extent, so no plan moves lines out of it. The pass then plans once more with the size cuts not
made (``keep``), builds those rows exactly as they will be committed, and takes that plan only if:

- each of its boundaries is one of main's and each main boundary it drops is a size cut;
- each merged row keeps at least the speaker placements main's rows keep for the same lines (the codec's own
  ``protect_segments`` then ``reveal_segments`` round trip);
- each merged row exists, and is fresh or rewrites an unlocked, undeleted row;
- every row of the plan, merged or not, encoded by the commit's codec with the transcript inline, has a
  ``transcript_segments`` field of at most ``FIELD_LIMIT`` and a document of at most ``DOCUMENT_LIMIT``.

Every row of a taken plan carries that encoding (``CHECKED_ENCODING``) and the commit writes those bytes. A
stretch that fails keeps main's cuts; a sibling row that fails, or no stretch left, means main's rows.
"""

import logging
from copy import deepcopy

from database import conversations
from database.conversations_v3_row_codec import CHECKED_ENCODING, encode_row
from models.transcript_segment import GROUPING_INTERNAL_FIELDS
from utils.conversations import speaker_grouping_storage
from utils.conversations.v3 import planner
from utils.executors import db_executor, run_blocking
from utils.firestore_document_size import estimate_firestore_document_bytes

logger = logging.getLogger(__name__)

# Firestore: a 1,048,487-byte property and a 1 MiB document. A merged row that later locks takes late speech
# through main's locked-row path; at these limits a late append as large as the row itself still fits both.
FIELD_LIMIT = 400 * 1024
DOCUMENT_LIMIT = 480 * 1024
# Plans tried per pass. Each failed attempt drops at least one stretch, and every attempt is one plan and build.
ATTEMPTS = 3
# Transient (``_v3_``): ``(stretch index, main parts it joins, speaker placements main's parts keep)`` of a merged
# window and of its row.
STRETCH_FIELD = '_v3_size_merged'


def _log(outcome, parts, field=0, document=0):
    # One line per merged row the final-row check judged; no uid or content.
    logger.info(
        'event=v3_transcript_size_merge outcome=%s parts=%d field_bytes=%d doc_bytes=%d',
        outcome,
        parts,
        field,
        document,
    )


def _starts(windows):
    return {planner.line_key(window['lines'][0]) for window in windows}


def pinned(groups, cuts, ownership):
    """Ids of stored, undeleted, unlocked rows that own lines on both sides of one of main's size cuts ``cuts``."""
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


_PLACEMENT_FIELDS = tuple(field for field in GROUPING_INTERNAL_FIELDS if field != speaker_grouping_storage.FIELD)


def _count(segments):
    return sum(any(field in segment for field in _PLACEMENT_FIELDS) for segment in segments)


def _stored_placements(uid, encoded):
    # The placements the encoded bytes keep, read back as the serving path reads them (on a copy).
    segments = deepcopy(
        conversations.decode_transcript_segments_blob(
            uid, encoded.get('transcript_segments'), bool(encoded.get('transcript_segments_compressed'))
        )
    )
    speaker_grouping_storage.reveal_segments(segments, uid, report_rejection=False)
    return _count(segments)


def _placements(uid, lines):
    # Speaker placements through the commit codec's own round trip (``protect_segments`` inside the encode,
    # then decode and ``reveal_segments``), on copies that are never stored.
    data = {'transcript_segments': [deepcopy(line['segment']) for line in lines]}
    with speaker_grouping_storage.quiet():
        encoded = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage]
            data, uid, 'standard', allow_offload=False
        )
    return _stored_placements(uid, encoded)


def evidence_lost(uid, windows, base):
    """Stretch indexes whose merged window keeps fewer speaker placements than main's windows for its lines.

    Each merged window's mark gains the count main's parts keep, which its checked encoding must also keep.
    """
    lost = set()
    for window in windows:
        mark = window.get(STRETCH_FIELD)
        if mark is None or mark[0] in lost:
            continue
        keys = {planner.line_key(line) for line in window['lines']}
        main = sum(_placements(uid, part['lines']) for part in base if planner.line_key(part['lines'][0]) in keys)
        window[STRETCH_FIELD] = (*mark[:2], main)
        if _placements(uid, window['lines']) < main:
            lost.add(mark[0])
            _log('kept_evidence', mark[1])
    return lost


def _sizes(uid, row, prior):
    encoded = encode_row(uid, row, prior, allow_offload=False)
    field = estimate_firestore_document_bytes({'transcript_segments': encoded.get('transcript_segments')}, None)
    return encoded, field, estimate_firestore_document_bytes(encoded, f"users/{uid}/conversations/{row['id']}")


def check(uid, rows, existing, accepted=None):
    """Stretch indexes whose rows would not store (``None``: a row outside every merge); passing rows get their
    checked encoding.

    Every row is checked, merged or not: a dropped cut can move a prior to a sibling window. Each rejected
    merged row logs its outcome; ``accepted`` (a list) receives ``(index, parts, field, document)`` of each
    passing merged row, logged by the caller once its plan is the one committed.
    """
    failed = set()
    for row in rows:
        row.pop(CHECKED_ENCODING, None)
        if row.get('deleted'):
            continue
        mark = row.get(STRETCH_FIELD)
        index, parts, expected = mark if mark is not None else (None, 1, 0)
        prior = existing.get(row['id'])
        if mark is not None and prior is not None and (prior.get('deleted') or not planner.is_unlocked(prior)):
            failed.add(index)
            _log('kept_locked', parts)
            continue
        try:
            encoded, field, document = _sizes(uid, row, prior)
        except Exception:
            failed.add(index)
            _log('kept_error' if mark is not None else 'kept_sibling', parts)
            continue
        if field > FIELD_LIMIT or document > DOCUMENT_LIMIT:
            failed.add(index)
            _log('kept_oversize' if mark is not None else 'kept_sibling', parts, field, document)
            continue
        if mark is not None:
            try:
                kept = _stored_placements(uid, encoded)
            except Exception:
                kept = -1
            if kept < expected:
                # The bytes to be written lost speaker evidence main keeps (e.g. a transient sidecar failure).
                failed.add(index)
                _log('kept_evidence', parts, field, document)
                continue
        row[CHECKED_ENCODING] = encoded
        if mark is not None and accepted is not None:
            accepted.append((index, parts, field, document))
    if failed:
        for row in rows:
            row.pop(CHECKED_ENCODING, None)
    return failed


async def merged_rows(uid, groups, base, cuts, existing, plan, build):
    """Rows with some of main's size cuts ``cuts`` dropped, or None for main's rows (``base``: main's windows).

    ``plan(keep)`` returns ``(windows, merge, reserved)``; ``build(windows, merge, reserved, effects)`` builds the
    rows and appends its side effects to ``effects`` instead of running them. They run only for the rows returned.
    """
    stretch = {planner.line_key(line): index for index, group in enumerate(groups) for line in group['lines']}
    main = _starts(base)
    keep = set(cuts)
    for _ in range(ATTEMPTS):
        windows, merge, reserved = await plan(frozenset(keep))
        if merge is not None:
            return None
        starts = _starts(windows)
        bad = {stretch.get(key) for key in (starts - main) | (main - starts - keep)}
        merged = set()
        for window in windows:
            joined = sum(planner.line_key(line) in keep for line in window['lines'][1:])
            if joined:
                index = stretch.get(planner.line_key(window['lines'][0]))
                window[STRETCH_FIELD] = (index, joined + 1, 0)
                merged.add(index)
        if not bad:
            bad = await run_blocking(db_executor, evidence_lost, uid, windows, base)
        if not bad:
            effects, accepted = [], []
            rows = await build(windows, merge, reserved, effects)
            bad = merged - {(row.get(STRETCH_FIELD) or (None,))[0] for row in rows}
            bad |= await run_blocking(db_executor, check, uid, rows, existing, accepted)
            if None in bad:
                return None  # a row outside every merge would not store as this plan builds it
            if not bad:
                if not merged:
                    return None
                for effect in effects:
                    await run_blocking(db_executor, effect)
                for _, parts, field, document in accepted:
                    _log('merged', parts, field, document)
                return rows
        narrowed = {key for key in keep if stretch.get(key) not in bad}
        if not narrowed or narrowed == keep:
            return None
        keep = narrowed
    return None
