"""Merge-only size cuts: drop a boundary only main's size estimate made, when the merged plan provably stores.

Main's planner cuts wherever its per-line estimate (``planner._transcript_bytes``, uncompressed, several times
the stored size) passes ``TRANSCRIPT_BUDGET``, so ordinary speech is cut mid-conversation. ``_plan_projection``
plans main's windows and records those pure size cuts (``planner.windows(size_cuts=...)``). It then plans once
more with them not made (``keep``), builds those rows exactly as they will be committed, and takes that plan
only if:

- each of its boundaries is one of main's and each main boundary it drops is a size cut;
- each merged row exists, commits final in this pass (ended, not provisional: ``not planner.is_unlocked``), and
  is fresh or rewrites an unlocked, undeleted row, so a live card only ever grows exactly as on main;
- every row of the plan, merged or not, encoded by the commit's codec with the transcript inline, has a
  ``transcript_segments`` field of at most ``FIELD_LIMIT`` and a document of at most ``DOCUMENT_LIMIT``;
- every stable line occurrence of the plan decodes and reveals (``reveal_segments`` accepts every sidecar) to
  exactly the speaker provenance (provider, unit, label, timing store) main's built rows decode to.

Every row of a taken plan carries its checked encoding (``CHECKED_ENCODING``) and the commit writes those bytes.
A stretch that fails keeps main's cuts; a sibling row or provenance that fails means main's rows.
"""

import logging
from copy import deepcopy

from database import conversations
from database.conversations_v3_row_codec import CHECKED_ENCODING, encode_row
from utils.conversations import speaker_grouping_storage
from utils.conversations.v3 import planner
from utils.executors import db_executor, run_blocking
from utils.firestore_document_size import estimate_firestore_document_bytes

logger = logging.getLogger(__name__)

# Firestore: a 1,048,487-byte property and a 1 MiB document; the margin leaves room for later late speech, and
# a late append past v3/locked_append's limits goes to a continuation row.
FIELD_LIMIT = 400 * 1024
DOCUMENT_LIMIT = 480 * 1024
# Plans tried per pass. Each failed attempt drops at least one stretch, and every attempt is one plan and build.
ATTEMPTS = 3
# Transient (``_v3_``): ``(stretch index, main parts it joins)`` of a merged window and of its row.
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


def _provenance(uid, row, encoded):
    """``{(segment id, start): (provider, unit, label, timing store)}`` the encoded row reads back, or None when
    any sidecar or the transcript fails to decode or authenticate."""
    try:
        segments = deepcopy(
            conversations.decode_transcript_segments_blob(
                uid, encoded.get('transcript_segments'), bool(encoded.get('transcript_segments_compressed'))
            )
        )
        if not speaker_grouping_storage.reveal_segments(segments, uid, report_rejection=False):
            return None
        origin = row['started_at'].timestamp()
        result = {}
        for segment in segments:
            speaker = segment.get('provider_speaker')
            key = (segment.get('id'), round(origin + float(segment.get('start') or 0), 3))
            result[key] = (
                tuple(speaker.get(field) for field in ('provider', 'scope', 'id', 'timing_store'))
                if isinstance(speaker, dict)
                else None
            )
        return result
    except Exception:
        return None


def _plan_provenance(uid, rows, existing, encodings=None):
    # One map for every line occurrence of a plan's rows; None when any row fails or a line occurs twice.
    result = {}
    for row in rows:
        if row.get('deleted'):
            continue
        encoded = (encodings or {}).get(id(row))
        if encoded is None:
            try:
                with speaker_grouping_storage.quiet():
                    encoded = encode_row(uid, row, existing.get(row['id']), allow_offload=False)
            except Exception:
                return None
        lines = _provenance(uid, row, encoded)
        if lines is None or result.keys() & lines.keys():
            return None
        result.update(lines)
    return result


def provenance_matches(uid, rows, main_rows, existing):
    """Whether the checked rows decode to exactly the speaker provenance of main's rows, line for line."""
    mine = _plan_provenance(
        uid, rows, existing, {id(row): row[CHECKED_ENCODING] for row in rows if CHECKED_ENCODING in row}
    )
    return mine is not None and mine == _plan_provenance(uid, main_rows, existing)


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
        index, parts = mark if mark is not None else (None, 1)
        prior = existing.get(row['id'])
        if mark is not None and planner.is_unlocked(row):
            # A row still open or provisional keeps growing as on main; only a final row merges.
            failed.add(index)
            _log('kept_live', parts)
            continue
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
        row[CHECKED_ENCODING] = encoded
        if mark is not None and accepted is not None:
            accepted.append((index, parts, field, document))
    if failed:
        for row in rows:
            row.pop(CHECKED_ENCODING, None)
    return failed


async def merged_rows(uid, groups, base, base_reserved, cuts, existing, plan, build):
    """Rows with some of main's size cuts ``cuts`` dropped, or None for main's rows (``base``: main's windows).

    ``plan(keep)`` returns ``(windows, merge, reserved)``; ``build(windows, merge, reserved, effects)`` builds the
    rows and appends its side effects to ``effects`` instead of running them. They run only for the rows returned.
    Main's rows are built once, on copies of its windows, only to compare speaker provenance.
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
                window[STRETCH_FIELD] = (index, joined + 1)
                merged.add(index)
                if not window['finished'] and index not in bad:
                    # An unfinished window builds an open row: it keeps growing as on main, never merged.
                    bad.add(index)
                    _log('kept_live', joined + 1)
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
                main_rows = await build([dict(window) for window in base], None, set(base_reserved), [])
                if not await run_blocking(db_executor, provenance_matches, uid, rows, main_rows, existing):
                    for _, parts, field, document in accepted:
                        _log('kept_provenance', parts, field, document)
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
