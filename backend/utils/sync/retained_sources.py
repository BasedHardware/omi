"""Revisit settled sources after a storage choice or a completed owner deletion."""

from collections import Counter
from datetime import datetime, timezone
import logging
import time

from google.cloud import firestore

from database import cap_hold_redrive as store, conversation_sources
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.batch_pipeline import go_session
from utils.sync import cap_hold, cap_hold_erasure, cap_hold_recovery

logger = logging.getLogger(__name__)
PAGE = 800
SECONDS = 30


def _settled(row):
    return (
        row.get('state') == 'retained'
        and row.get('retain_audio') is True
        and row.get('cleanup_pending') is False
        and not row.get('failed_reconciliation')
        and isinstance(row.get('retained_at'), datetime)
        and row.get('retention_reason') in ('retained_no_copy', 'retained_unknown')
    )


def _links(row):
    # A destination for one gap or one of several units cannot authorize erasing
    # the rest. Older admissions have no proof of the untrimmed input.
    ids = row.get('retained_conversation_ids')
    job = row.get('batch_job_id')
    if (
        not isinstance(ids, list)
        or not 0 < len(ids) <= 128
        or not all(isinstance(i, str) and conversation_sources.names_a_document(i) for i in ids)
        or row.get('text_coverage')
        or row.get('source_slice')
        or row.get('audio_parts')
        or not isinstance(job, str)
        or not go_session.is_handle(job)
        or row.get('whole_audio_job') != job
        or type(row.get('retained_segments')) is not int
        or row['retained_segments'] != 1
    ):
        return set()
    return set(ids)


def _authorized(uid, row):
    if not _settled(row) or account_deletion_blocks_user_work(uid, fresh=True):
        return False
    if cap_hold_recovery._storage_disabled(uid):
        return True
    ids = _links(row)
    # The app sends DELETE only after Undo ends. A pending marker, merge
    # or queued deletion alone is not a carried-out owner deletion.
    return bool(ids) and conversation_sources.deletions_carried_out(uid, ids) == ids


def _visit(snap, choices, deleted, owner=None):
    path = snap.reference.path.split('/')
    if len(path) != 4 or path[0] != 'users' or path[2] != cap_hold.COLLECTION or not path[1]:
        return 'invalid'
    uid = path[1]
    if owner is not None and owner != uid:
        return 'invalid'
    row = snap.to_dict() or {}
    if not _settled(row):
        return 'other'
    if uid not in choices:
        choices[uid] = cap_hold_recovery._storage_disabled(uid)
    if not choices[uid]:
        ids = _links(row)
        if not ids:
            return 'unknown_link'
        seen = deleted.setdefault(uid, {})
        missing = ids.difference(seen)
        if missing:
            confirmed = conversation_sources.deletions_carried_out(uid, missing)
            seen.update({key: key in confirmed for key in missing})
        if not all(seen[key] for key in ids):
            return 'kept'
    return 'erased' if cap_hold_erasure.erase_retained(uid, snap, _authorized) else 'changed'


def _check(rows, owner=None):
    counts, choices, deleted = Counter(), {}, {}
    deadline = time.monotonic() + SECONDS
    last = None
    for snap in rows:
        try:
            counts[_visit(snap, choices, deleted, owner)] += 1
        except Exception:
            counts['deferred'] += 1
        last = snap.reference.path
        if time.monotonic() >= deadline:
            break
    logger.info(
        'event=cap_retained_recheck trigger=%s visited=%d erased=%d unknown_link=%d deferred=%d',
        'owner' if owner else 'daily',
        sum(counts.values()),
        counts['erased'],
        counts['unknown_link'],
        counts['deferred'] + counts['invalid'] + counts['changed'],
    )
    return last


def owner_rows(uid, conversation_id):
    field = firestore.FieldFilter('retained_at', '<=', datetime.now(timezone.utc))
    if conversation_id:
        field = firestore.FieldFilter('retained_conversation_ids', 'array_contains', conversation_id)
    return list(cap_hold.holds(uid).where(filter=field).limit(50).stream(timeout=10))


def recheck_owner(uid, conversation_id=None):
    """Best effort after the response. The daily rotation catches failures and overflow."""
    try:
        _check(owner_rows(uid, conversation_id), uid)
    except Exception:
        logger.warning('event=cap_retained_recheck trigger=owner outcome=deferred')


def daily_page():
    """Share the existing sweep cadence, one independent bounded page at a time."""
    try:
        client = cap_hold.get_firestore_client()
        cursor = client.collection('cap_hold_redrive').document('retained')
        progress = cursor.get(timeout=5, retry=None)
        previous = progress.to_dict() or {}
        today = datetime.now(timezone.utc).date().isoformat()
        if previous.get('completed') == today:
            return
        rows = store.page('retained', after=previous.get('after'), firestore_client=client, limit=PAGE)
        last = _check(rows)
        done = len(rows) < PAGE and (not rows or last == rows[-1].reference.path)
        fields = {'after': None if done else last, 'completed': today if done else None}
        # A crash replays the last page. A slower overlapping pass cannot rewind it.
        if progress.exists:
            cursor.update(fields, option=firestore.LastUpdateOption(progress.update_time), timeout=5, retry=None)
        else:
            cursor.create(fields, timeout=5, retry=None)
    except Exception:
        logger.warning('event=cap_retained_recheck trigger=daily outcome=deferred')
