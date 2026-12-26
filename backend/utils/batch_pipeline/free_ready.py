"""Ready text of a free owner: released only as a whole recording that still fits that month's minutes.

The backlog release publishes finished text of paid owners only. In the ``free-ready-text`` cohort a free owner's
passes too, but never past the plan's monthly minutes and never as a recording cut short:

- The unit is a recording: pending pieces up to the pause that ends a conversation on Home, closed over whole
  uploads, because an upload is charged as one. Every piece must be finished.
- A piece is charged to the month ``prepare_accounting`` picks, for old audio the month it was recorded in. Its
  whole length counts here, the charge itself is the speech in it, so the charge is never larger.
- One recording at a time: the owner row keeps the grant, and the next one is judged only when every upload of the
  last is charged, or a day after its last piece.
- A recording that began to appear is finished: its pieces go before a held or unfinished one that came in front of
  them later, also when other uploads used the minutes meanwhile or the owner left the cohort.
- A piece in quarantine that can still recover holds its own upload. One of another upload is not seen here.

What waits behind a recording that does not fit, or is not finished, waits too. Everything runs in merge's commit
transaction, which also writes the grant. Any doubt refuses.
"""

import logging
import math
from datetime import datetime, timezone
from threading import Lock

from cachetools import TTLCache

from config.conversations_v3_timing import boundary_seconds
from config.plan_catalog import allocation_limit
from config.rollout_cohorts import FREE_READY_TEXT_COHORT, in_rollout_cohort
from config.subscription_promo import PROMO_FIELD, effective_promo_subscription_payload
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_legacy_period import capture_period, legacy_period, stamped_period
from database.batch_pipeline_projection_usage import usage_stamp
from database.funded_usage_session import read_month
from database.sync_content_documents import sync_content_document
from database.sync_ledger_ownership import BATCH_PARTIAL_STATUS  # sync_ledger pulls Cloud Tasks into the GPU worker.
from models.users import Subscription
from utils.batch_pipeline.held_terminal import held_without_recovery

logger = logging.getLogger(__name__)
FIELD = 'free_ready'  # On the owner row: the recording being released.
FREE_PLAN = 'basic'
MAX_ROWS = 100
PAGE_ROWS = 100
BEGUN_ROWS = 20
REFUSED_SECONDS = 600  # A refused recording is not read again before this.
RETRY_SECONDS = 60  # The same for a reason that ends by itself.
PARKED_SECONDS = 86400  # No piece is longer.
RECENT_SECONDS = 72 * 3600  # Later, a piece is charged to the month of its recording (``late_period``).
SETTLED_SECONDS = 86400  # Some uploads end without a charge: they hold the next recording no longer than this.
_refused: TTLCache = TTLCache(maxsize=10_000, ttl=REFUSED_SECONDS)
_retry: TTLCache = TTLCache(maxsize=10_000, ttl=RETRY_SECONDS)
_refused_lock = Lock()


def first_pending(tx, owner: dict, key: str, held) -> dict | None:
    """The owner's earliest pending piece, or the next one of a recording that began to appear.

    A piece that came in front of it later goes first only while nothing holds it back.
    """
    head = tx.first_pending(key)
    grant = owner.get(FIELD)
    if not grant or not head or _covers(grant, head) or (head['state'] == 'result_ready' and not held(head)):
        return head
    done = (key, grant['at'])
    with _refused_lock:
        if done in _refused or done in _retry:
            return head
    cursor = tuple(grant['from'])  # Committed with the grant, so never pending itself.
    while page := tx.pending_page(key, BEGUN_ROWS, after=cursor):
        for row in page:
            if _position(row) <= grant['through'] and _covers(grant, row) and row['state'] == 'result_ready':
                return row
        cursor = (page[-1]['capture_at'], page[-1]['segment_id'])
        if len(page) < BEGUN_ROWS or list(cursor) > grant['through']:
            break
    with _refused_lock:
        _refused[done] = 'free_done'
    return head


def step_back(owner: dict, key: str, job: dict) -> None:
    """The release refused a piece of a begun recording: what waits in front of it gets its ordinary turn for a minute.

    A refusal of what is in front does not count, or the turn would never end.
    """
    if (grant := owner.get(FIELD)) and _covers(grant, job):
        with _refused_lock:
            _retry[(key, grant['at'])] = 'refused'


def refusal(tx, owner: dict, job: dict, now: float, store) -> str | None:
    """Why this free owner's piece stays held, or None. The grant is left on ``owner`` for the caller to write."""
    owner_id, segment = job.get('owner_id', ''), job['segment_id']
    grant = owner.get(FIELD)
    if grant and _covers(grant, job):
        owner[FIELD] = {**grant, 'passed': now}
        return None
    if not in_rollout_cohort(owner_id, FREE_READY_TEXT_COHORT):
        return 'unpaid'
    with _refused_lock:
        known = _refused.get((owner_id, segment)) or _retry.get((owner_id, segment))
    if known:
        return known
    client = get_data_plane_firestore_client()
    if grant and not _charged(client, owner_id, grant, now):
        with _refused_lock:
            _retry[(owner_id, segment)] = 'free_uncharged'
        return 'free_uncharged'
    reason, granted = _judge(tx, client, job, now, store)
    if granted is None:
        with _refused_lock:
            _refused[(owner_id, segment)] = reason
        return reason
    owner[FIELD] = granted
    return None


def _judge(tx, client, job: dict, now: float, store) -> tuple[str, dict | None]:
    owner_id = job['owner_id']
    if not _free(client, owner_id, now):
        return 'unpaid', None
    # Parking and its release both write this row. Read before the pending pieces, so none changes sides in between.
    parked = tx.get('allowance_holds', job['owner_key'])
    rows, siblings = _recording(tx, job)
    if not rows or (parked and _parked(tx, store, rows)):
        return 'free_unfinished', None
    needed: dict[str, float] = {}
    uploads = {row['projection_binding']['content_id'] for row in rows}
    for row in (*rows, *siblings):
        intake = tx.get('intakes', row['projection_binding']['job_id'])
        for month in _months(row, intake, now):
            needed[month] = needed.get(month, 0.0) + row['duration_seconds']
    if len(needed) == 1:  # An upload is charged for all its speech less what it was charged before.
        paid = _paid(client, owner_id, siblings)
        needed = {month: seconds - paid for month, seconds in needed.items()}
    limit = allocation_limit(FREE_PLAN, 'transcription')
    if limit is None or any(_used(client, owner_id, month) + seconds > limit for month, seconds in needed.items()):
        return 'free_minutes', None
    return '', {
        'at': now,
        'passed': now,
        'from': _position(rows[0]),
        'through': _position(rows[-1]),
        'uploads': sorted(uploads),
    }


def _position(row: dict) -> list:
    return [row['capture_at'], row['segment_id']]


def _covers(grant: dict, job: dict) -> bool:
    content = (job.get('projection_binding') or {}).get('content_id')
    return grant['from'] <= _position(job) <= grant['through'] and content in grant['uploads']


def _free(client, owner_id: str, now: float) -> bool:
    """No paid plan or trial stored, cloud storage not turned off, no other recogniser chosen. Unreadable is no."""
    try:
        user = client.collection('users').document(owner_id)
        own = 'transcription_preferences.uses_custom_stt'
        fields = user.get(field_paths=['subscription', PROMO_FIELD, 'private_cloud_sync_enabled', own]).to_dict()
        if not fields or fields.get('private_cloud_sync_enabled') is False:
            return False
        if (fields.get('transcription_preferences') or {}).get('uses_custom_stt'):
            return False
        stored = dict(fields.get('subscription') or {'plan': FREE_PLAN})
        if stored.get('plan') == 'free':
            stored['plan'] = FREE_PLAN
        subscription = Subscription.model_validate(stored)
        if stored.get('status') == 'trialing' or (subscription.trial_end or 0) > now:
            return False
        clock = datetime.fromtimestamp(now, timezone.utc)
        effective = effective_promo_subscription_payload(subscription.model_dump(), fields.get(PROMO_FIELD), now=clock)
        return effective['plan'] == FREE_PLAN
    except Exception as error:
        logger.warning('event=free_ready outcome=plan_unavailable exception_type=%s', type(error).__name__)
        return False


def _recording(tx, job: dict) -> tuple[list[dict], list[dict]]:
    """The pending pieces of the recording, and the pieces of its uploads that are published already.

    No pieces when one is unfinished or there are more than ``MAX_ROWS``. The candidate is the owner's earliest
    pending piece: merge asks the release for nothing behind an unfinished one.
    """
    rows, siblings = [], []
    wanted: set[str] = set()  # Pieces of the same uploads that were not met yet.
    end, cursor, gap = 0.0, None, boundary_seconds(cohesion=True)[0]
    while len(rows) < MAX_ROWS:
        page = tx.pending_page(job['owner_key'], PAGE_ROWS, after=cursor)
        for row in page:
            if rows and row['capture_at'] - end > gap and not _waiting(tx, wanted, siblings):
                return rows, siblings
            if not _usable(row) or (not rows and row['segment_id'] != job['segment_id']):
                return [], []
            rows.append(row)
            wanted |= set(row['projection_binding']['segment_ids'])
            wanted -= {piece['segment_id'] for piece in (*rows, *siblings)}
            end = max(end, row['capture_at'] + row['duration_seconds'])
        if len(page) < PAGE_ROWS:
            return (rows, siblings) if not _waiting(tx, wanted, siblings) else ([], [])
        cursor = (rows[-1]['capture_at'], rows[-1]['segment_id'])
    return [], []


def _usable(row: dict) -> bool:
    length = row.get('duration_seconds')
    return (
        row.get('state') == 'result_ready'
        and not row.get('shadow')
        and bool(row.get('projection_binding'))
        and isinstance(length, (int, float))
        and math.isfinite(length)
        and length >= 0
    )


def _waiting(tx, wanted: set[str], siblings: list[dict]) -> bool:
    """Whether a sibling can still come, by the rule that lets ``prepare_accounting`` charge the upload without it.

    One with a published result joins ``siblings``. Parked and quarantined pieces are not ``merge_pending``, but
    they come back.
    """
    waiting = False
    for segment in sorted(wanted):
        row, entry = tx.get('jobs', segment), tx.get('results', segment)
        if row.get('merge_pending') or not (entry or held_without_recovery(row)):
            waiting = True
            continue
        wanted.discard(segment)
        if row and entry and entry.get('projection_state') != 'erased':
            siblings.append(row)
    return waiting


def _parked(tx, store, rows: list[dict]) -> bool:
    """Whether a piece parked for the allowance, of any upload, belongs to this recording. It is not pending."""
    key, gap = rows[0]['owner_key'], boundary_seconds(cohesion=True)[0]
    start = rows[0]['capture_at'] - gap
    end = max(row['capture_at'] + row['duration_seconds'] for row in rows) + gap
    page = store.allowance_page(key, (start - PARKED_SECONDS, ''), PAGE_ROWS, before=end)
    held = (tx.get('jobs', segment) for segment in page)
    return len(page) == PAGE_ROWS or any(
        row['capture_at'] + (row.get('duration_seconds') or 0) >= start for row in held
    )


def _months(job: dict, intake: dict, now: float) -> set[str]:
    """Every month ``prepare_accounting`` may charge this piece to, now or if projection runs later."""
    chosen = (
        stamped_period(job)
        or (job.get('idle_backlog') or {}).get('period')
        or legacy_period(job)
        or intake.get('usage_period')
    )
    current = datetime.fromtimestamp(now, timezone.utc)
    if chosen:
        return {usage_stamp(current, chosen).strftime('%Y-%m')}
    late = capture_period(job, enqueued_before=now - RECENT_SECONDS)
    if late:
        return {late}
    soon = datetime.fromtimestamp(now + RECENT_SECONDS, timezone.utc)
    months = {current.strftime('%Y-%m'), soon.strftime('%Y-%m')}
    return months | {capture_period(job, enqueued_before=math.inf) or current.strftime('%Y-%m')}


def _used(client, owner_id: str, month: str) -> float:
    begin = datetime.strptime(month, '%Y-%m').replace(tzinfo=timezone.utc)
    hours = [row for _, row in read_month(owner_id, begin, begin, firestore_client=client)]
    return max(sum(row.get(name, 0) for row in hours) for name in ('transcription_seconds', 'speech_seconds'))


def _ledger(client, owner_id: str, content: str) -> dict:
    return sync_content_document(client, owner_id, content).get().to_dict() or {}


def _paid(client, owner_id: str, siblings: list[dict]) -> float:
    """Seconds that uploads were charged for already, never more than their published pieces are long."""
    published: dict[str, float] = {}
    for row in siblings:
        content = row['projection_binding']['content_id']
        published[content] = published.get(content, 0.0) + row['duration_seconds']
    paid = 0.0
    for content, seconds in published.items():
        ledger = _ledger(client, owner_id, content)
        if ledger.get('status') == BATCH_PARTIAL_STATUS:
            paid += min(seconds, ledger.get('usage_committed_seconds') or 0)
    return paid


def _charged(client, owner_id: str, grant: dict, now: float) -> bool:
    """Whether every upload of the last recording was charged after it was granted, or will not be charged.

    A partial cannot close while one of its pieces is ready but not published, so a later charge includes them. An
    upload whose conversation was deleted, or whose record has expired, is not charged. One that ends without a
    charge and without a trace of it is waited for ``SETTLED_SECONDS``.
    """
    if now - grant['passed'] > SETTLED_SECONDS:
        return True
    for content in grant['uploads']:
        ledger = _ledger(client, owner_id, content)
        at = ledger.get('usage_committed_at')
        if (
            ledger
            and ledger.get('status') != 'completed'
            and (ledger.get('result') or {}).get('reason_code') != 'source_deleted'
            and not (isinstance(at, datetime) and at.timestamp() >= grant['at'])
        ):
            return False
    return True
