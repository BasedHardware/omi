"""Playback repair: walk the marker queue, and rebuild only the lists that miss stored audio."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import json
import logging
import re
import threading
from typing import Any

from google.api_core.exceptions import FailedPrecondition, GoogleAPICallError, NotFound
from google.cloud import firestore
from prometheus_client import Counter as MetricCounter, Gauge

from config import playback_repair as limits
from config.batch_pipeline_projection_rebuild import enabled as durable_debt_enabled
from database import record_projection_rebuild as jobs
from database._client import get_firestore_client
from database.firestore_document_probe import FIRESTORE_BILLED_READS
from utils.batch_pipeline.record_projection_rebuild import RawProjectionInvalid, classify, rebuild

logger = logging.getLogger(__name__)
PASS_MARKERS = 1000
OLD_SHARE = 250  # At least this many of a pass go to markers older than the recent window.
CHUNK = 100
WORKERS = 32
# One pass may not spend more than this. It is charged before the pass starts, so a killed pod cannot hide spending.
PASS_READS = 12000
PASS_LISTINGS = 4000
LISTINGS_PER_CHECK = 3  # Encoded chunks, raw packs, regional raw packs.
SETTLE = timedelta(minutes=15)  # Pusher's own retries finish first.
RECENT = timedelta(days=14)
OLD_LAP_EVERY = timedelta(days=1)
GONE_AFTER = timedelta(days=1)
ROW_FIELDS = [
    'deleted',
    'discarded',
    'sync_merged_into',
    'v3_audio_erased',
    'private_cloud_sync_enabled',
    'record_lane_owner',
    'record_upload_sessions',
    'recording',
    'status',
]
MAINTENANCE_COLLECTION = 'record_projection_maintenance'
STATE_DOCUMENT = 'playback-repair-v1'
TERMINAL_SWEEP_COOLDOWN = timedelta(days=1)
# Outcomes that settle the marker: nothing is left to repair.
SETTLED = {True: 'rebuilt', False: 'owner_gone', 'unchanged': 'unchanged', 'too_large': 'too_large'}
DISPOSITIONS = MetricCounter('omi_projection_rebuild_dispositions', 'Projection marker outcomes', ['disposition'])
READS = Gauge('omi_projection_rebuild_pass_reads', 'Observed Firestore billed-equivalent reads for the pass')
EXACT_DEPTH = Gauge('omi_projection_rebuild_depth', 'Full queue count from the hourly census')
RECENT_WAIT = Gauge(
    'omi_projection_rebuild_recent_wait_seconds', 'How long the newest unvisited stretch of the queue has waited'
)
BUDGET_STOPPED = Gauge('omi_projection_rebuild_budget_stopped', 'The job stopped at its daily read or total cost limit')
SPENT = Gauge('omi_projection_rebuild_spent_usd', 'Estimated total cost of the repair so far')
LAST_PASS = Gauge('omi_projection_rebuild_last_pass_timestamp_seconds', 'When a pass last ended without an error')

_PERMISSION_NAME = re.compile(r'[a-z][a-z0-9]*\.[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+')
_POLICY_NAME = re.compile(
    r'(?:(?:(?:organizations|folders|projects)/[a-zA-Z0-9_-]+/)?(?:constraints|policies)/'
    r'|policies/cloudresourcemanager\.googleapis\.com%2[Ff](?:organizations|folders|projects)%2[Ff]'
    r'[a-zA-Z0-9_-]+/denypolicies/)?[a-zA-Z0-9_.-]{1,255}'
)


def _log_queue_rpc_failure(client, method, error):
    credentials = getattr(client, '_credentials', None)
    caller = getattr(credentials, 'service_account_email', None)
    fields = {
        'event': 'record_projection_rebuild_rpc_failure',
        'caller_service_account_email': caller if isinstance(caller, str) and '@' in caller else None,
        'database': getattr(client, '_database_string', None),
        'rpc_method': method,
        'grpc_status_code': getattr(error.grpc_status_code, 'name', None),
    }
    if error.reason and re.fullmatch(r'[A-Z][A-Z0-9_]{0,62}', error.reason):
        fields['reason'] = error.reason
    if error.domain and re.fullmatch(r'[a-zA-Z0-9.-]{1,253}', error.domain):
        fields['domain'] = error.domain
    # ErrorInfo can also carry a resource path, principal, or other request data.
    metadata = error.metadata or {}
    permission = metadata.get('permission', '')
    if _PERMISSION_NAME.fullmatch(permission):
        fields['permission'] = permission
    policy = metadata.get('policy') or metadata.get('policyName') or metadata.get('constraint', '')
    if _POLICY_NAME.fullmatch(policy):
        fields['policy'] = policy
    logger.warning('%s', json.dumps(fields))


def _page(collection, *, top, floor, after, limit, timeout):
    """Newest first: markers requested at or before ``top`` and after ``floor``, from the saved position."""
    query = collection.order_by('requested_at', direction=firestore.Query.DESCENDING).order_by(
        '__name__', direction=firestore.Query.DESCENDING
    )
    if after:
        query = query.start_after([after['requested_at'], collection.document(after['id'])])
    else:
        query = query.start_at([top])
    if floor is not None:
        query = query.end_before([floor])
    return list(query.limit(limit).stream(timeout=timeout, retry=None))


class _Pass:
    def __init__(self, client, budget, *, apply, now, counts):
        self.client, self.budget, self.apply, self.now, self.counts = client, budget, apply, now, counts
        self.lock, self.listings, self.sync = threading.Lock(), 0, {}
        self.unreadable = Counter()

    def _listed(self, amount=1):
        with self.lock:
            self.listings += amount

    def chunk(self, docs, pool):
        """One batched row read, then listings and repairs in parallel."""
        due = []
        for doc in docs:
            data = doc.to_dict() or {}
            if marker_matches(doc, data):
                due.append((doc, data['owner_id'], data['conversation_id']))
            else:
                self.counts['invalid'] += 1
        users = self.client.collection('users')
        refs = {(uid, cid): users.document(uid).collection('conversations').document(cid) for _, uid, cid in due}
        rows = self._get({key: ref for key, ref in refs.items()}, ROW_FIELDS)
        # Consent is read before any listing. One account read serves its whole pass.
        owners = {uid for uid, cid in refs if rows[uid, cid] is not None} - self.sync.keys()
        accounts = self._get({uid: users.document(uid) for uid in owners}, ['private_cloud_sync_enabled'])
        for uid, account in accounts.items():
            self.sync[uid] = account is not None and account.get('private_cloud_sync_enabled', True) is not False
        futures = [pool.submit(self._one, doc, uid, cid, rows[uid, cid]) for doc, uid, cid in due]
        for future in futures:
            self.counts[future.result()] += 1

    def _get(self, refs, fields):
        if not refs:
            return {}
        paths = {ref.path: key for key, ref in refs.items()}
        found = self.client.get_all(list(refs.values()), field_paths=fields, timeout=self.budget.timeout(), retry=None)
        return {paths[snapshot.reference.path]: snapshot.to_dict() if snapshot.exists else None for snapshot in found}

    def _one(self, doc, uid, cid, row):
        try:
            self.budget.check()
            return self._disposition(doc, uid, cid, row)
        except (FailedPrecondition, NotFound):
            return 'changed'  # Never clear a newer socket's debt.
        except Exception as error:
            logger.warning('event=projection_repair_marker_error exception_type=%s', type(error).__name__)
            return 'error'

    def _disposition(self, doc, uid, cid, row):
        if row is None or any(row.get(key) for key in ('deleted', 'discarded', 'sync_merged_into', 'v3_audio_erased')):
            if self.now - doc.create_time < GONE_AFTER:
                return 'gone_recently'
            return self._settle(doc, 'owner_gone')
        if not self.sync[uid]:
            return 'sync_off'
        mark = row.get('private_cloud_sync_enabled')
        if mark is False or (not mark and row.get('record_lane_owner') == 'batch_live_v1'):
            return 'marked_off'  # The account has storage on, but this row's own mark refuses a list or playback.
        if row.get('status') == 'in_progress' or row.get('record_upload_sessions'):
            return 'recording'
        if not jobs.preflight_projection(uid, cid, firestore_client=self.client):
            return 'held'  # A deletion or a privacy hold forbids even listing. The marker stays for a later pass.
        unreadable: set[str] = set()
        state = classify(uid, cid, unreadable=unreadable)
        self._listed(LISTINGS_PER_CHECK)
        if unreadable:
            with self.lock:
                self.unreadable.update(unreadable)
            # The marker is the only record of stored audio that cannot be played, so it stays. What can be listed is.
            if state == 'incomplete' and self.apply:
                self._listed(LISTINGS_PER_CHECK)
                with suppress(RawProjectionInvalid):
                    rebuild(uid, cid, repair=True)
            return 'unreadable_piece'
        if state == 'complete':
            if self.apply and row.get('recording'):
                # An earlier repair may have written the list and stopped before the finished cards got it.
                synced = jobs.sync_cards(uid, cid, firestore_client=self.client)
                if synced not in SETTLED:
                    return synced or 'deferred'
                state = 'cards_updated' if synced is True else state
            return self._settle(doc, state)
        if state not in ('empty', 'incomplete') or not self.apply:
            return state
        if state == 'empty':
            return self._retire(doc, uid, cid)
        self._listed(LISTINGS_PER_CHECK)
        try:
            result = rebuild(uid, cid, repair=True)
        except RawProjectionInvalid:
            return 'raw_invalid'  # Its marker stays too: a stored piece was refused.
        if result in SETTLED:
            return self._settle(doc, SETTLED[result])
        return result or 'deferred'

    def _retire(self, doc, uid, cid):
        """Drop a marker with nothing to list, unless an upload has started since: then its marker must survive."""
        return jobs.retire_stale(
            uid,
            cid,
            observed_update_time=doc.update_time,
            allow_legacy=True,
            firestore_client=self.client,
        )

    def _settle(self, doc, disposition):
        """Delete the marker only if nobody replaced it since this pass read it."""
        if self.apply:
            doc.reference.delete(
                option=self.client.write_option(last_update_time=doc.update_time),
                timeout=self.budget.timeout(),
                retry=None,
            )
        return disposition


def _cost(state):
    return state['total_reads'] * limits.READ_USD + state['total_listings'] * limits.LISTING_USD


def _load_state(raw, now) -> dict[str, Any]:
    """Spending is shared by both modes; each mode keeps its own place in the queue."""
    state: dict[str, Any] = {'total_reads': 0, 'total_listings': 0, 'day': None, 'day_reads': 0, 'modes': {}, **raw}
    day = now.date().isoformat()
    if state['day'] != day:
        state.update(day=day, day_reads=0)
    return state


def _charge(state, reads, listings):
    state['day_reads'] += reads
    state['total_reads'] += reads
    state['total_listings'] += listings


def _start_laps(place, now):
    """``recent`` walks what arrived since its last lap; ``old`` revisits everything before that once a day."""
    if not place.get('recent'):
        done = place.get('recent_done')
        place['recent'] = {'top': now - SETTLE, 'floor': done or now - RECENT, 'started': now, 'first': done is None}
    finished = place.get('old_done_at')
    if not place.get('old') and (finished is None or now - finished >= OLD_LAP_EVERY):
        place['old'] = {'top': place['recent']['floor']}


def run(*, mode, budget, firestore_client=None, report=None, marker_limit=0):
    if mode not in {'apply', 'count'}:
        raise ValueError('invalid projection repair mode')
    if not durable_debt_enabled():
        return {'event': 'record_projection_rebuild', 'outcome': 'disabled'}
    client = firestore_client if firestore_client is not None else get_firestore_client()
    counts = Counter()
    report = report if report is not None else {}
    report.update(event='record_projection_rebuild', mode=mode, dispositions=counts, attempted=0)
    started_reads, now = billed_reads(), datetime.now(timezone.utc)
    collection = client.collection(jobs.COLLECTION)
    ref = client.collection(MAINTENANCE_COLLECTION).document(STATE_DOCUMENT)

    def save(state):
        ref.set(state, timeout=budget.timeout(), retry=None)

    state = _load_state(ref.get(timeout=budget.timeout(), retry=None).to_dict() or {}, now)
    place = state['modes'].setdefault(mode, {'markers': 0})
    reserve = limits.READ_USD * PASS_READS + limits.LISTING_USD * PASS_LISTINGS
    over = state['day_reads'] + PASS_READS > limits.MAX_DAILY_READS or _cost(state) + reserve > limits.MAX_TOTAL_USD
    BUDGET_STOPPED.set(over)
    SPENT.set(_cost(state))
    if over:
        LAST_PASS.set(now.timestamp())  # Stopped on purpose; its own alert says so.
        report.update(outcome='budget_stopped', day_reads=state['day_reads'], spent_usd=round(_cost(state), 2))
        return report
    room = marker_limit - place['markers'] if marker_limit else PASS_MARKERS
    if room <= 0:
        LAST_PASS.set(now.timestamp())
        report['outcome'] = 'limit_reached'
        return report
    _start_laps(place, now)
    _charge(state, PASS_READS, PASS_LISTINGS)
    save(state)
    work = _Pass(client, budget, apply=mode == 'apply', now=now, counts=counts)
    pool = ThreadPoolExecutor(WORKERS)
    room = min(room, PASS_MARKERS)
    try:
        for lane in ('recent', 'old'):
            lap = place.get(lane)
            # A pass that reaches the end of the recent lane gives the rest to the older one.
            size = (
                room - report['attempted'] - (min(OLD_SHARE, room // 4) if lane == 'recent' and place.get('old') else 0)
            )
            if not lap or size <= 0:
                continue
            docs = _page(
                collection,
                top=lap['top'],
                floor=lap.get('floor'),
                after=lap.get('after'),
                limit=size,
                timeout=budget.timeout(),
            )
            stopped = False
            for start in range(0, len(docs), CHUNK):
                if billed_reads() - started_reads > PASS_READS - 1500 or work.listings > PASS_LISTINGS - 6 * CHUNK:
                    stopped = report['pass_limit_reached'] = True
                    break
                chunk = docs[start : start + CHUNK]
                work.chunk(chunk, pool)
                report['attempted'] += len(chunk)
                place['markers'] += len(chunk)
                lap['after'] = {'requested_at': (chunk[-1].to_dict() or {}).get('requested_at'), 'id': chunk[-1].id}
                save(state)  # Still charged in full; an interrupted chunk is walked again.
            if len(docs) < size and not stopped:
                if lane == 'recent':
                    place['recent_done'] = lap['top']
                else:
                    place['old_done_at'] = now
                place[lane] = None
    except GoogleAPICallError as error:
        _log_queue_rpc_failure(client, 'RunQuery', error)
        raise
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        report['listings'], report['unreadable'] = work.listings, dict(work.unreadable)
        # Settle the charge to what the pass used, also after its deadline. Only a killed pod stays charged in full.
        _charge(state, billed_reads() - started_reads - PASS_READS, work.listings - PASS_LISTINGS)
        ref.set(state, timeout=5, retry=None)
    recent = place.get('recent') or {}
    # Until the first lap ends, the wait is the age of that lap, not the 14 days it covers.
    waiting = recent.get('started') if recent.get('first') else recent.get('floor') or place.get('recent_done')
    report['recent_wait_seconds'] = max(0, (now - (waiting or now)).total_seconds())
    report.update(spent_usd=round(_cost(state), 2), day_reads=state['day_reads'], markers=place['markers'])
    RECENT_WAIT.set(report['recent_wait_seconds'])
    SPENT.set(_cost(state))
    # One unreadable recording waits for the next lap; a tenth of the pass failing is an outage.
    failed = counts['error'] * 10 > report['attempted']
    report['outcome'] = 'error' if failed else 'ok'
    if not failed:
        LAST_PASS.set(now.timestamp())
    return report


def marker_matches(doc, data):
    try:
        return data.get('kind') == jobs.KIND and doc.id == jobs.marker_id(
            data.get('owner_id'), data.get('conversation_id')
        )
    except ValueError:
        return False


def billed_reads():
    return int(
        sum(
            sample.value
            for metric in FIRESTORE_BILLED_READS.collect()
            for sample in metric.samples
            if sample.name == 'omi_firestore_billed_reads_total'
        )
    )


def run_job(*, seconds=60, standalone=False):
    from config import record_seal_repair as config
    from utils.batch_pipeline.record_seal_budget import SweepBudget, BudgetExhausted

    if not durable_debt_enabled() or (not standalone and not config.enabled()):
        return {'event': 'record_projection_rebuild', 'outcome': 'disabled'}
    config.require_runtime()
    budget = SweepBudget(seconds)
    report = {}
    started_reads = billed_reads()
    try:
        with budget.interrupt_io():
            return run(mode=limits.mode(), budget=budget, report=report, marker_limit=limits.marker_limit())
    except BudgetExhausted:
        report.update(event='record_projection_rebuild', outcome='budget_exhausted')
        return report
    finally:
        report['document_reads'] = billed_reads() - started_reads
        READS.set(report['document_reads'])
        for outcome, count in report.get('dispositions', {}).items():
            DISPOSITIONS.labels(disposition=outcome).inc(count)


def run_sweep(*, budget, client, report):
    """Walk one fixed cohort by ID, independent of writers and consumer rotation."""
    cursor = client.collection(MAINTENANCE_COLLECTION).document('terminal-sweep-v1')
    state = cursor.get(timeout=budget.timeout(), retry=None).to_dict() or {}
    now = datetime.now(timezone.utc)
    report['scanned'] = 0
    if state.get('complete'):
        completed_at = state.get('completed_at')
        if completed_at is not None and now - completed_at < TERMINAL_SWEEP_COOLDOWN:
            report['outcome'] = 'complete'
            return
        # Older checkpoints recorded no completion time. Start a new cohort
        # immediately for those checkpoints, and after the cooldown thereafter.
        state = {}
    cutoff = state.get('cutoff') or now
    query = client.collection(jobs.COLLECTION).order_by('__name__').limit(256)
    if state.get('after'):
        query = query.start_after({'__name__': client.collection(jobs.COLLECTION).document(state['after'])})
    page = list(query.stream(timeout=budget.timeout(), retry=None))
    after = state.get('after')
    counts = Counter()
    report['dispositions'] = counts
    for doc in page:
        report['scanned'] += 1
        data = doc.to_dict() or {}
        if doc.create_time <= cutoff and marker_matches(doc, data):
            try:
                if jobs.retire_terminal(
                    doc, data['owner_id'], data['conversation_id'], client=client, timeout=budget.timeout()
                ):
                    counts['owner_gone'] += 1
            except (FailedPrecondition, NotFound):
                counts['changed'] += 1
        after = doc.id
        # Bound replay after interruption without writing one checkpoint per marker.
        if report['scanned'] % 32 == 0:
            cursor.set({'cutoff': cutoff, 'after': after}, timeout=budget.timeout(), retry=None)
    complete = len(page) < 256
    checkpoint = {'cutoff': cutoff, 'after': after, 'complete': complete}
    if complete:
        checkpoint['completed_at'] = datetime.now(timezone.utc)
    cursor.set(checkpoint, timeout=budget.timeout(), retry=None)
    report['outcome'] = 'complete' if complete else 'ok'
