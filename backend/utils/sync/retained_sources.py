"""Revisit settled sources after a storage choice or a completed owner deletion."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any
import logging
import time

from google.api_core.exceptions import FailedPrecondition
from google.cloud import firestore
from prometheus_client import Counter as MetricCounter, Gauge

from database import (
    archive_links,
    cap_hold_redrive as store,
    conversation_sources,
    conversation_tombstones,
)
from database import rpc_deadline
from database.audio_erasure_debt import add_cap_window
from database.batch_account_authority_schema import SPEAKER_PRIVACY_VERSION
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.batch_pipeline import go_session
from utils.sync import cap_hold, cap_hold_erasure, cap_hold_recovery

logger = logging.getLogger(__name__)
PAGE = 800
SECONDS = 30
LINK_DAYS = 7
# Reserve time for the attempt write, the one-second lookup and the result write.
LINK_HEADROOM = 5
LINK_ATTEMPTS = MetricCounter('omi_held_content_link_attempts', 'Reserved daily link lookups')
LINK_AGE = Gauge('omi_held_content_link_oldest_age_seconds', 'Oldest unresolved link in the last or current rotation')
LINK_OBSERVED = Gauge('omi_held_content_link_observed_at_seconds', 'Last retained rotation observation')

ROTATION_AGE = Gauge('omi_held_content_retained_rotation_age_seconds', 'Age of the open retained rotation')
ROTATION_OBSERVED = Gauge('omi_held_content_retained_rotation_observed_at_seconds', 'Last retained cursor read')
VISITS = MetricCounter('omi_held_content_retained_visits', 'Retained checks by result, including retries', ['outcome'])


UNKNOWN_CHOICE_TIME = MetricCounter(
    'omi_held_content_retained_undated_opt_out', 'Disabled preferences without a verifiable start time'
)


def _settled(row: dict[str, Any]) -> bool:
    return (
        row.get('state') == 'retained'
        and row.get('retain_audio') is True
        and row.get('cleanup_pending') is False
        and not row.get('failed_reconciliation')
        and isinstance(row.get('retained_at'), datetime)
        and row.get('retention_reason') in ('retained_no_copy', 'retained_unknown')
    )


def _links(row: dict[str, Any]) -> set[str]:
    # Every destination must be bound to the original untrimmed upload.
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
        or len(ids) != len(set(ids))
        or row['retained_segments'] != len(ids)
        or type(row.get('whole_audio_segments')) is not int
        or row['whole_audio_segments'] != len(ids)
        or row.get('retained_link_non_unique')
        or row.get('retained_links_complete') is not True
    ):
        return set()
    return set(ids)


def _terminal(client: Any, uid: str, cid: str) -> str | None:
    seen = set()
    while conversation_sources.names_a_document(cid) and cid not in seen and len(seen) < 32:
        seen.add(cid)
        target, state = archive_links.resolve(client, uid, cid)
        if state != 'deleted' or not conversation_sources.names_a_document(target):
            return None
        if conversation_tombstones.deletion_of(client, uid, target):
            return target
        # A merge can leave only its marker after the source card is gone.
        marker = client.collection('users').document(uid).collection('deleted_conversations').document(target)
        mark = marker.get(timeout=5, retry=None).to_dict() or {}
        if mark.get('legal_hold_deferred'):
            return None
        next_id = mark.get('sync_merged_into')
        if not next_id and mark.get('kept_by_merge'):
            next_id = archive_links.manual_target(client, uid, target, None)
        if not isinstance(next_id, str):
            return None
        cid = next_id
    return None


def _deleted(uid: str, ids: set[str]) -> set[str]:
    client = cap_hold.get_firestore_client()
    ends = {cid: _terminal(client, uid, cid) for cid in ids}
    targets = {end for end in ends.values() if end}
    if not targets:
        return set()
    removed = conversation_sources.deletions_carried_out(uid, targets, client=client)
    return {cid for cid, end in ends.items() if end in removed}


def _off_for_day(uid: str) -> bool:
    owner = cap_hold.get_firestore_client().collection('users').document(uid)
    snap = owner.get(
        field_paths=[
            'private_cloud_sync_enabled',
            'private_cloud_sync_disabled_at',
            'private_cloud_sync_disabled_version',
            SPEAKER_PRIVACY_VERSION,
        ],
        timeout=2,
        retry=None,
    )
    data = snap.to_dict() or {}
    if data.get('private_cloud_sync_enabled') is not False:
        return False
    since = data.get('private_cloud_sync_disabled_at')
    version = data.get('private_cloud_sync_disabled_version')
    # Compare the server commit and read clocks. Profile update_time can refer to an unrelated edit.
    if (
        not isinstance(since, datetime)
        or since.tzinfo is None
        or not isinstance(snap.read_time, datetime)
        or snap.read_time.tzinfo is None
        or since > snap.read_time
        or type(version) is not int
        or version < 1
        or type(data.get(SPEAKER_PRIVACY_VERSION)) is not int
        or version != data[SPEAKER_PRIVACY_VERSION]
    ):
        UNKNOWN_CHOICE_TIME.inc()
        return False
    return snap.read_time - since >= timedelta(days=1)


def _authorized(uid: str, row: dict[str, Any], *, by_choice: bool) -> bool:
    if not _settled(row) or account_deletion_blocks_user_work(uid, fresh=True):
        return False
    if by_choice:
        return _off_for_day(uid)
    ids = _links(row)
    # The app sends DELETE after Undo. Acceptance can atomically write both
    # the tombstone and deleted=True before the cleanup runner finishes.
    return bool(ids) and _deleted(uid, ids) == ids


class _PageFull(Exception):
    """Leave this source as the first row of the next page."""


def _require_lookup_time() -> None:
    left = rpc_deadline.remaining()
    if left is not None and left < LINK_HEADROOM:
        raise _PageFull


def _retry_link(uid: str, snap: Any, row: dict, now: datetime) -> Any:
    """Reserve one attempt per UTC day. A lost response never reopens a deleted row."""
    count = row.get('retained_link_attempts')
    receipt = row.get('retained_link_receipt')
    day = now.date().isoformat()
    if (
        type(count) is not int
        or not 0 <= count < LINK_DAYS
        or not timedelta() <= now - row['retained_at'] < timedelta(days=LINK_DAYS)
        or (row.get('retained_link_day') or '') >= day
        or not isinstance(receipt, dict)
        or receipt.get('job_id') != row.get('batch_job_id')
        or not snap.update_time
    ):
        return snap
    _require_lookup_time()
    with rpc_deadline.rpc_deadline(time.monotonic() + 2):
        if account_deletion_blocks_user_work(uid, fresh=True):
            return snap
    _require_lookup_time()
    ref = snap.reference
    with rpc_deadline.rpc_deadline(time.monotonic() + 2):
        reserved = ref.update(
            {'retained_link_attempts': count + 1, 'retained_link_day': day},
            option=firestore.LastUpdateOption(snap.update_time),
            timeout=2,
            retry=None,
        )
    LINK_ATTEMPTS.inc()
    links = cap_hold_recovery.retained_links(uid, row, receipt)
    if not links.get('retained_link_non_unique') and not _links({**row, **links}):
        return snap
    ref.update(
        {**links, 'retained_link_pending': False, 'retained_link_receipt': firestore.DELETE_FIELD},
        option=firestore.LastUpdateOption(reserved.update_time),
        timeout=3,
        retry=None,
    )
    return ref.get(timeout=3, retry=None)


def _visit(snap: Any, choices: dict[str, bool], deleted: dict[str, dict[str, bool]], owner: str | None = None) -> str:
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
        try:
            with rpc_deadline.rpc_deadline(time.monotonic() + 2):
                choices[uid] = owner is None and _off_for_day(uid)
        except Exception:
            # An unavailable preference grants no authority. Independent
            # conversation deletion evidence can still be checked.
            _require_lookup_time()
            choices[uid] = False
            logger.warning('event=cap_retained_recheck outcome=preference_unavailable')
    if not choices[uid]:
        if owner is None and row.get('retained_link_pending') is True:
            snap = _retry_link(uid, snap, row, datetime.now(timezone.utc))
            row = snap.to_dict() or {}
            if not _settled(row):
                return 'changed'
        ids = _links(row)
        if not ids:
            return 'non_unique' if row.get('retained_link_non_unique') is True else 'unknown_link'
        seen = deleted.setdefault(uid, {})
        missing = ids.difference(seen)
        if missing:
            confirmed = _deleted(uid, missing)
            seen.update({key: key in confirmed for key in missing})
        if not all(seen[key] for key in ids):
            return 'partial' if any(seen[key] for key in ids) else 'kept'

    def authorize(key: str, current: dict[str, Any]) -> bool:
        return _authorized(key, current, by_choice=choices[uid])

    return 'erased' if cap_hold_erasure.erase_retained(uid, snap, authorize) else 'changed'


def _check(rows: list[Any], owner: str | None = None) -> Any:
    counts, choices, deleted = Counter(), {}, {}
    deadline = time.monotonic() + SECONDS
    last = None
    for snap in rows:
        if deadline - time.monotonic() < LINK_HEADROOM:
            break
        try:
            with rpc_deadline.rpc_deadline(deadline):
                outcome = _visit(snap, choices, deleted, owner)
        except _PageFull:
            break
        except Exception:
            # Retry a truncated tail on a fresh page. A row that consumed
            # the entire page by itself must not starve every later source.
            if last is not None and deadline - time.monotonic() < LINK_HEADROOM:
                break
            outcome = 'deferred'
        VISITS.labels(outcome=outcome).inc()
        counts[outcome] += 1
        if owner is None and outcome in ('unknown_link', 'deferred', 'changed'):
            row = snap.to_dict() or {}
            if row.get('retained_link_pending') is True and isinstance(row.get('retained_at'), datetime):
                at = int(row['retained_at'].timestamp())
                counts['oldest'] = min(counts['oldest'] or at, at)
        last = snap
        if time.monotonic() >= deadline:
            break
    logger.info(
        'event=cap_retained_recheck trigger=%s visited=%d erased=%d unknown_link=%d partial=%d deferred=%d',
        'owner' if owner else 'daily',
        sum(n for key, n in counts.items() if key != 'oldest'),
        counts['erased'],
        counts['unknown_link'] + counts['non_unique'],
        counts['partial'],
        counts['deferred'] + counts['invalid'] + counts['changed'],
    )
    return last, counts


def owner_rows(uid: str, conversation_id: str | None) -> list[Any]:
    field = firestore.FieldFilter('retained_at', '<=', datetime.now(timezone.utc))
    if conversation_id:
        field = firestore.FieldFilter('retained_conversation_ids', 'array_contains', conversation_id)
    return list(cap_hold.holds(uid).where(filter=field).limit(50).stream(timeout=10))


def recheck_owner(uid: str, conversation_id: str | None = None) -> None:
    """Best effort after the response. The daily rotation catches failures and overflow."""
    try:
        _check(owner_rows(uid, conversation_id), uid)
    except Exception:
        logger.warning('event=cap_retained_recheck trigger=owner outcome=deferred')


def _publish_age(oldest: float | None, now: datetime) -> None:
    LINK_AGE.set(max(0, now.timestamp() - oldest) if oldest else 0)
    LINK_OBSERVED.set(now.timestamp())


def daily_page():
    """Share the existing sweep cadence, one independent bounded page at a time."""
    try:
        client = rpc_deadline.bind_firestore_client(cap_hold.get_firestore_client())
        cursor = client.collection('cap_hold_redrive').document('retained')
        progress = cursor.get(timeout=5, retry=None)
        previous = progress.to_dict() or {}
        now = datetime.now(timezone.utc)
        today = now.date().isoformat()
        before = previous.get('before')
        _publish_age(min((t for t in (previous.get('oldest'), previous.get('last_oldest')) if t), default=None), now)
        if previous.get('completed') == today:
            ROTATION_AGE.set(0)
            ROTATION_OBSERVED.set(now.timestamp())
            return
        revision = progress.update_time
        if before is None:
            # Persist the start before querying the index. An unavailable
            # index or a failed first page must not reset the clock.
            before = now
            if progress.exists:
                opened = cursor.update(
                    {'before': before}, option=firestore.LastUpdateOption(revision), timeout=5, retry=None
                )
            else:
                opened = cursor.create({'before': before}, timeout=5, retry=None)
            revision = opened.update_time
        ROTATION_AGE.set(max(0, (now - before).total_seconds()))
        ROTATION_OBSERVED.set(now.timestamp())
        try:
            rows = store.retained_page(before, after=previous.get('after'), firestore_client=client, limit=PAGE)
        except FailedPrecondition:
            logger.error('event=cap_retained_recheck trigger=daily outcome=index_unavailable')
            return
        last, counts = _check(rows)
        totals = Counter(previous.get('totals') or {})
        totals.update(
            unknown_link=counts['unknown_link'] + counts['non_unique'],
            partial=counts['partial'],
            deferred=counts['deferred'] + counts['changed'] + counts['invalid'],
        )
        done = len(rows) < PAGE and (not rows or last is rows[-1])
        after = previous.get('after')
        if last is not None:
            after = {'path': last.reference.path, 'at': last.to_dict()['retained_at']}
        start = previous.get('window_start') or before - timedelta(days=1)
        oldest = min((t for t in (previous.get('oldest'), counts.get('oldest')) if t), default=None)
        fields: dict[str, Any] = {
            'oldest': None if done else oldest,
            'last_oldest': oldest if done else previous.get('last_oldest'),
            'after': None if done else after,
            'completed': today if done else None,
            'before': None if done else before,
            'totals': {} if done else dict(totals),
            'window_start': before if done else start,
        }
        batch = client.batch()
        if done:
            add_cap_window(
                batch,
                client,
                start,
                before,
                unknown_link=totals['unknown_link'],
                partial=totals['partial'],
                deferred=totals['deferred'],
            )
        # A crash replays the last page. A slower overlapping pass cannot rewind it.
        batch.update(cursor, fields, option=firestore.LastUpdateOption(revision))
        batch.commit(timeout=5, retry=None)
        if done:
            ROTATION_AGE.set(0)
        _publish_age(min((t for t in (oldest, fields['last_oldest']) if t), default=None), now)
    except Exception:
        logger.warning('event=cap_retained_recheck trigger=daily outcome=deferred')
