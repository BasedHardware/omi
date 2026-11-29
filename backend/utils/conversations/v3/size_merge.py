"""Merge-only size cuts: drop a boundary only main's size estimate made, when the merged row provably stores.

Main's planner cuts wherever its per-line estimate (``planner._transcript_bytes``, uncompressed, several times
the stored size) passes ``TRANSCRIPT_BUDGET``, so ordinary speech is cut mid-conversation. ``_plan_projection``
plans main's windows and records those pure size cuts (``planner.windows(size_cuts=...)``). It then plans once
more with them not made (``keep``) and builds those rows exactly as they will be committed. The plan is taken
per stretch only if:

- each of its boundaries is one of main's and each main boundary it drops is a size cut: a dropped size cut
  never adds or moves a cut (such as the two-hour cap counted from an earlier start);
- each merged row (one spanning a dropped cut) exists, and is fresh or rewrites an unlocked, undeleted row;
- each merged row, encoded by the commit's codec with the transcript inline, has a ``transcript_segments``
  field of at most ``FIELD_LIMIT`` and a document of at most ``DOCUMENT_LIMIT`` (Firestore's storage size).

A merged row carries that encoding (``CHECKED_ENCODING``) and the commit writes those bytes. Any stretch that
fails keeps main's cuts. If no stretch is left, or the attempts run out, the caller builds main's rows.
"""

import logging

from database.conversations_v3_row_codec import CHECKED_ENCODING, encode_row
from utils.conversations.v3 import planner
from utils.executors import db_executor, run_blocking
from utils.firestore_document_size import estimate_firestore_document_bytes

logger = logging.getLogger(__name__)

# Firestore: a 1,048,487-byte property and a 1 MiB document. The margin covers what the commit stamps afterwards.
FIELD_LIMIT = 768 * 1024
DOCUMENT_LIMIT = 900 * 1024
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


def check(uid, rows, existing, accepted=None):
    """Stretch indexes whose merged rows would not store; every passing merged row gets its checked encoding.

    Each rejected row logs its outcome; ``accepted`` (a list) receives ``(parts, field, document)`` of each
    passing row, logged by the caller once its plan is the one committed.
    """
    failed = set()
    for row in rows:
        mark = row.get(STRETCH_FIELD)
        if mark is None or mark[0] in failed:
            continue
        index, parts = mark
        row.pop(CHECKED_ENCODING, None)
        prior = existing.get(row['id'])
        if prior is not None and (prior.get('deleted') or not planner.is_unlocked(prior)):
            failed.add(index)
            _log('kept_locked', parts)
            continue
        try:
            encoded = encode_row(uid, row, prior, allow_offload=False)
            field = estimate_firestore_document_bytes({'transcript_segments': encoded.get('transcript_segments')}, None)
            document = estimate_firestore_document_bytes(encoded, f"users/{uid}/conversations/{row['id']}")
        except Exception:
            failed.add(index)
            _log('kept_error', parts)
            continue
        if field > FIELD_LIMIT or document > DOCUMENT_LIMIT:
            failed.add(index)
            _log('kept_oversize', parts, field, document)
            continue
        row[CHECKED_ENCODING] = encoded
        if accepted is not None:
            accepted.append((index, parts, field, document))
    for row in rows:
        if (row.get(STRETCH_FIELD) or (None,))[0] in failed:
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
                window[STRETCH_FIELD] = (index, joined + 1)
                merged.add(index)
        if not bad:
            effects, accepted = [], []
            rows = await build(windows, merge, reserved, effects)
            bad = merged - {(row.get(STRETCH_FIELD) or (None,))[0] for row in rows}
            bad |= await run_blocking(db_executor, check, uid, rows, existing, accepted)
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
