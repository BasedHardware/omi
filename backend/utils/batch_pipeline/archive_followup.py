"""Bounded, repeatable archive metadata delivery on the periodic maintenance owner."""

import asyncio
import json
import logging
import time
from datetime import datetime, timezone

from google.api_core.exceptions import NotFound
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from prometheus_client import Counter, Gauge

from config.record_audio import record_identity
from database import archive_links as links, conversation_tombstones as tombstones, session_audio_purge_jobs as jobs
from database._client import get_firestore_client
from database.sync_content_documents import sync_content_document
from utils.executors import batch_serving_executor, run_blocking, storage_executor
from utils.other import storage
from utils.other.private_sync_get_metrics import Reader, object_get_reader

logger = logging.getLogger(__name__)
_next_counts = 0.0
# Only new originals participate. A create-only upload can reuse a much older generation.
_FIRST_CREATION = links.FIRST_CREATION


def _load_original(blob, uid):
    if not blob.name.startswith((f'raw-mobile-batch/{uid}/', f'raw-sync/{uid}/')) or any(
        part in ('', '.', '..') for part in blob.name.split('/')
    ):
        raise ValueError('archive owner mismatch')
    blob.reload(timeout=5, retry=None)
    return blob.time_created is not None and blob.time_created >= _FIRST_CREATION


def patch(blob, uid, ids, uncertain, *, completed_empty=False, incomplete=False, legacy=False):
    """Patch only the generation loaded and checked by deliver."""
    metadata = dict(blob.metadata or {})
    previous = links.final_ids(metadata)
    combined = sorted(previous | set(ids))
    if combined or completed_empty:
        metadata[links.FINAL] = json.dumps(combined, separators=(',', ':'))
    if incomplete:
        metadata[links.UNCERTAIN] = links.INCOMPLETE
    elif legacy and metadata.get(links.UNCERTAIN) != links.INCOMPLETE:
        metadata[links.UNCERTAIN] = links.LEGACY
    elif (
        metadata.get(links.UNCERTAIN) not in (links.INCOMPLETE, links.LEGACY)
        and combined
        and (uncertain or bool(previous - set(ids)))
    ):
        metadata[links.UNCERTAIN] = 'true'
    if metadata != blob.metadata:
        blob.metadata = metadata
        blob.patch(
            if_generation_match=int(blob.generation),
            if_metageneration_match=int(blob.metageneration),
            timeout=5,
            retry=None,
        )
    return set(combined)


OUTCOMES = Counter(
    'omi_sync_archive_outcomes_total',
    'Uploads, not files, measured from first ready to row retirement, which can be later than first linkage.',
    ['outcome', 'within_3h'],
)


def _outcome(row, current):
    previous = row.get('archive_outcome', current)
    if previous == current:
        return current
    if {previous, current} & {'linked', 'linked_incomplete'}:
        return 'linked_incomplete'
    return 'other'


def _retired(row, outcome):
    # Generation-specific retry children and suppression receipts are not uploads.
    if 'generation' not in row:
        ready_at = row.get('ready_at')
        within = 'unknown'
        if isinstance(ready_at, (float, int)):
            within = 'yes' if time.time() - ready_at <= 3 * 3600 else 'no'
        OUTCOMES.labels(_outcome(row, outcome), within).inc()


def _owe_delivered(client, tx, uid, deleted):
    """Arm before retiring or advancing the link. The runner must still prove the whole file."""
    marks = client.collection('users').document(uid).collection(tombstones.COLLECTION)
    pending = []
    for cid in deleted:
        mark = marks.document(cid).get(transaction=tx).to_dict() or {}
        # A later cascade adds ERASED_WITH without clearing the earlier merge flag.
        direct = tombstones.ERASES_VOICE_SAMPLES in mark and not mark.get('kept_by_merge')
        if not direct and tombstones.ERASED_WITH not in mark:
            continue
        ref = jobs.originals_ref(client, uid, cid)
        pending.append((ref, cid, ref.get(transaction=tx).to_dict() or {}))
    for ref, cid, previous in pending:
        jobs.arm_originals(tx, ref, uid, cid, 'open', previous)


def settle(client, snapshot, blob, applied, edges, suppressed, uncertain, partial, gone=False):
    """The final deletion and redirect reads share the queue acknowledgement transaction."""
    ref = snapshot.reference
    outcome = 'other'
    if gone:
        outcome = 'file_gone'
    elif applied:
        incomplete = suppressed or (blob.metadata or {}).get(links.UNCERTAIN) == links.INCOMPLETE
        outcome = 'linked_incomplete' if incomplete else 'linked'
    elif snapshot.to_dict().get('empty') and not suppressed and not partial:
        outcome = 'no_sound'

    @firestore.transactional
    def commit(tx):
        current = ref.get(transaction=tx)
        if current.update_time != snapshot.update_time:
            return
        row = current.to_dict()
        uid = row['owner']
        resolved = dict(edges)
        states = [links.resolve(client, uid, cid, tx, resolved) for cid in applied]
        deleted = {cid for cid, state in states if state == 'deleted'}
        now = time.time()
        debt = ref.parent.document(links.key('missed', uid, blob.name, str(blob.generation))) if suppressed else None
        previous = (debt.get(transaction=tx).to_dict() or {}) if debt is not None else {}
        if deleted and links.cleanup_enabled():
            _owe_delivered(client, tx, uid, deleted)
        if debt is not None:
            since = previous.get('since', now)
            cause = 'covered' if row.get('covered') and not applied else 'missed'
            tx.set(
                debt,
                {
                    **{k: v for k, v in previous.items() if not k.endswith(('_since', '_expiry'))},
                    'owner': uid,
                    'path': blob.name,
                    'generation': int(blob.generation),
                    'state': cause,
                    'deleted': sorted(deleted.union(previous.get('deleted', []))),
                    'since': since,
                    cause + '_since': since,
                    'due': now + 86400,
                    'uncertain': bool(suppressed or uncertain or previous.get('uncertain')),
                    **({'expiry': row['expiry'], cause + '_expiry': row['expiry']} if row.get('expiry') else {}),
                },
            )
        changed = set(resolved.values()) - applied
        unknown = any(state == 'unknown' for _, state in states)
        advance = {'offset': row.get('offset', 0) + 1, 'due': now}
        if not partial:
            advance['archive_outcome'] = _outcome(row, outcome)
        if unknown and not changed and row.get('offset', 0) + 1 < len(row['paths']):
            # One missing destination must not strand unrelated siblings.
            child = ref.parent.document(links.key('retry', ref.id, blob.name, str(blob.generation)))
            tx.set(
                child,
                {
                    **{k: v for k, v in row.items() if not k.endswith(('_since', '_expiry'))},
                    'paths': [blob.name],
                    'offset': 0,
                    'generation': int(blob.generation),
                    'state': 'unresolved',
                    'unresolved_since': row['since'],
                    'edges': resolved,
                    'due': now + 86400,
                    **({'unresolved_expiry': row['expiry']} if row.get('expiry') else {}),
                },
            )
            tx.update(ref, {**advance, 'archive_outcome': _outcome(row, 'other')})
        elif changed or unknown:
            tx.update(
                ref, {**links.transition(row, 'unresolved'), 'edges': resolved, 'due': now + (1 if changed else 86400)}
            )
        elif row.get('offset', 0) + 1 < len(row['paths']):
            tx.update(ref, {**advance, 'edges': resolved})
        elif partial:
            tx.update(ref, {**links.transition(row, 'waiting'), 'offset': 0, 'edges': resolved, 'due': now + 300})
        else:
            tx.delete(ref)
            return bool(deleted), True
        return bool(deleted), False

    committed = commit(client.transaction())
    if committed and committed[1]:
        _retired(snapshot.to_dict(), outcome)
    if committed and committed[0]:
        DELETED.inc()


def deliver(client, bucket, snapshot):
    row = snapshot.to_dict()
    uid = row['owner']
    option = client.write_option(last_update_time=snapshot.update_time)
    ref = snapshot.reference
    if row['state'] in ('missed', 'covered'):
        blob = bucket.blob(row['path'], generation=row['generation'])
        if blob.exists(timeout=5, retry=None):
            ref.update({'due': time.time() + 86400}, option=option)
        else:
            ref.delete(option=option)
        return
    name = row['paths'][row.get('offset', 0)]
    blob = bucket.blob(name, generation=row.get('generation'))
    try:
        eligible = _load_original(blob, uid)
        skipped = 'too_old' if blob.time_created is not None else 'other'
    except NotFound:
        if time.time() - row.get('registered', row['since']) < 600:
            raise
        eligible = False
        skipped = "file_gone"
    if not eligible:
        remaining = [path for path in row['paths'] if path != name]
        if remaining:
            ref.update(
                {'paths': remaining, 'offset': 0, 'due': time.time(), 'archive_outcome': _outcome(row, skipped)},
                option=option,
            )
        else:
            ref.delete(option=option)
            _retired(row, skipped)
        return
    ids = set(row.get('ids', []))
    suppressed = row.get('suppressed', False)
    uncertain = row.get('uncertain', False)
    partial = row.get('partial', False)
    if row['state'] == 'waiting':
        # Cache hit, live alias, Go handback, or admission still pending.
        ledger = sync_content_document(client, uid, row['content']).get().to_dict() or {}
        canonical = ledger.get('record_content_id')
        authoritative = not canonical
        if canonical and row.get('hint') and canonical == record_identity(uid, row['hint'])[0]:
            # A coverage alias can be a snapshot of an unfinished recording.
            latest = sync_content_document(client, uid, canonical).get().to_dict() or {}
            if (
                latest.get('status') == 'completed'
                and latest.get('job_id')
                and latest['job_id'] == ledger.get('job_id')
            ):
                authoritative = True
                ledger = latest
        result = ledger.get('result') or {}
        proof = links.evidence(result)
        joined = bool(ledger.get('coalescing'))
        if ledger.get('status') == 'completed':
            cut = links.ledger_cut(client, uid, canonical if canonical and authoritative else row['content'], ledger)
            joined |= bool(cut.get('joined'))
            if cut['archive_cut']:
                proof = links.INCOMPLETE
                suppressed = True
        if ledger.get('status') != 'completed' or proof == 'unknown' or (not authoritative and proof == 'empty'):
            attempts = row.get('attempts', 0) + 1
            delay = min(86400, 60 * 2 ** min(attempts, 11))
            ref.update({'attempts': attempts, 'due': time.time() + delay}, option=option)
            return
        expiry = ledger.get('expires_at')
        ids.update(links.destinations(result))
        suppressed |= links.suppressed(result)
        # A cached ledger may have lost the original joined membership.
        ref.update(
            {
                **links.transition(row, 'ready'),
                'ids': sorted(ids),
                **({'expiry': expiry.timestamp(), 'ready_expiry': expiry.timestamp()} if expiry else {}),
                'uncertain': True,
                'suppressed': suppressed,
                'legacy': links.legacy(result, joined=joined),
                'partial': False,
                'empty': proof == 'empty',
                'due': time.time(),
            },
            option=option,
        )
        return
    if not ids and not suppressed and (partial or not row.get('empty')) and row['state'] != 'unresolved':
        ref.update({**links.transition(row, 'waiting'), 'due': time.time() + 300}, option=option)
        return
    edges = dict(row.get('edges', {}))
    for cid in ids:
        links.resolve(client, uid, cid, edges=edges)
    gone = False
    try:
        applied = patch(
            blob,
            uid,
            ids.union(edges.values()),
            uncertain or len(ids) > 1,
            completed_empty=bool(row.get('empty')) and not ids and not suppressed and not partial,
            incomplete=suppressed,
            legacy=row.get("legacy", False),
        )
    except NotFound:
        if time.time() - row.get('registered', row['since']) < 600:
            raise
        gone = True
        applied, edges, suppressed = set(), {}, False
    settle(client, snapshot, blob, applied, edges, suppressed, uncertain, partial, gone)


@object_get_reader(Reader.ARCHIVE_RECONCILE)
def reconcile(snapshot, *, firestore_client=None):
    db = firestore_client if firestore_client is not None else get_firestore_client()
    row = snapshot.to_dict()
    bucket = storage.get_private_cloud_sync_bucket()
    try:
        with storage.owner_storage_write_gate(row['owner'], bucket):
            deliver(db, bucket, snapshot)
    except links.UnresolvedRedirect:
        snapshot.reference.update(
            {**links.transition(row, 'unresolved'), 'due': time.time() + 86400},
            option=db.write_option(last_update_time=snapshot.update_time),
        )
    except Exception:
        snapshot.reference.update(
            {'due': time.time() + 300}, option=db.write_option(last_update_time=snapshot.update_time)
        )
        raise


DELETED = Counter('omi_sync_archive_deleted_total', 'Archive link deliveries with a closed destination')
WAITING = Gauge('omi_sync_archive_waiting_rows', 'Outstanding archive work', ['cause'])
OLDEST = Gauge('omi_sync_archive_oldest_seconds', 'Age of oldest outstanding archive work', ['cause'])
OVERDUE = Gauge('omi_sync_archive_overdue_rows', 'Archive work over 30 days beyond original expiry', ['cause'])


REASON_ROWS = Gauge('omi_sync_archive_waiting_uploads', 'Distinct waiting uploads', ['reason'])
REASON_FILES = Gauge('omi_sync_archive_waiting_files', 'Distinct waiting files by latest registration', ['reason'])
REASON_AGE = Gauge('omi_sync_archive_waiting_oldest_seconds', 'Oldest waiting upload', ['reason'])


def waiting_report(work, now):
    totals = {reason: [0, 0, 0] for reason in links.WAIT_REASONS}
    # Same sparse index as the oldest-age report. Bound this diagnostic
    # projection to about 720k daily reads at a ten-minute cadence, never publish a partial count.
    try:
        waiting = work.order_by('waiting_since').limit(5_001)
        # Rebundling can put the same original on multiple upload rows.
        latest = {}
        rows = waiting.select(['wait_reason', 'since', 'registered', 'paths']).stream(timeout=5, retry=None)
        for index, snap in enumerate(rows):
            if index == 5_000:
                logger.warning('event=archive_followup outcome=reason_report_overflow')
                return None
            row = snap.to_dict()
            reason = row.get('wait_reason')
            reason = reason if reason in links.WAIT_REASONS else 'other'
            totals[reason][0] += 1
            totals[reason][2] = max(totals[reason][2], now - row['since'])
            registered = row.get('registered', row['since'])
            for path in row['paths']:
                if path not in latest or registered > latest[path][0]:
                    latest[path] = (registered, reason)
    except Exception as error:
        # A diagnostic scan failure must not reset the sweep cadence.
        logger.warning('event=archive_followup outcome=reason_report_failed exception_type=%s', type(error).__name__)
        return None
    for _, reason in latest.values():
        totals[reason][1] += 1
    return totals


AGED = Gauge('omi_sync_archive_aged_links', 'Active archive links older than a fortnight', ['state'])


def clear_report():
    global _next_counts
    _next_counts = 0.0
    for gauge in (WAITING, OLDEST, OVERDUE, AGED, REASON_ROWS, REASON_FILES, REASON_AGE):
        gauge.clear()


def report(work, now):
    results = []
    for state in ('waiting', 'ready', 'unresolved', 'missed', 'covered'):
        since = state + '_since'
        oldest = next(work.order_by(since).select([since]).limit(1).stream(), None)
        age = max(0, now - oldest.to_dict()[since]) if oldest else 0
        count = work.where(filter=FieldFilter('state', '==', state)).count().get()[0][0].value
        overdue = work.where(filter=FieldFilter(state + '_expiry', '<', now - 30 * 86400)).count().get()[0][0].value
        aged = None
        if state in ('waiting', 'ready', 'unresolved'):
            query = work.where(filter=FieldFilter(since, '<', now - 14 * 86400))
            aged = query.count().get(timeout=5, retry=None)[0][0].value
        results.append((state, count, age, overdue, aged))
    return results, waiting_report(work, now)


def publish_report(rows, reasons=None):
    if reasons is None:
        for gauge in (REASON_ROWS, REASON_FILES, REASON_AGE):
            gauge.clear()
    for reason, (uploads, files, age) in (reasons or {}).items():
        REASON_ROWS.labels(reason).set(uploads)
        REASON_FILES.labels(reason).set(files)
        REASON_AGE.labels(reason).set(age)
    for state, count, age, overdue, *aged in rows:
        if aged and aged[0] is not None:
            AGED.labels(state).set(aged[0])
        WAITING.labels(state).set(count)
        OLDEST.labels(state).set(age)
        OVERDUE.labels(state).set(overdue)
        logger.info('event=archive_followup cause=%s rows=%d oldest_seconds=%d overdue=%d', state, count, age, overdue)


def due(work, now):
    return list(work.where(filter=FieldFilter('due', '<=', now)).order_by('due').limit(64).stream(timeout=5))


def _load_page(firestore_client):
    if not links.enabled():
        return None
    db = firestore_client if firestore_client is not None else get_firestore_client()
    work = links.collection(client=db)
    return db, work, due(work, time.time())


def revisit_shared(client, now):
    if not links.cleanup_enabled() or not links.enabled():
        return
    selected = jobs.shared_page(client, now)
    if not selected:
        return
    uid, refs = selected
    with storage.audio_purge_gate(uid):
        rows = {}
        for ref in refs:
            snap = ref.get(timeout=2, retry=None)
            row = snap.to_dict() or {}
            if row.get('original_owner') == uid and row.get('last_outcome') == 'shared':
                rows[row['original_id']] = snap
        if rows:
            bucket = storage.get_private_cloud_sync_bucket()
            storage.audio_purge.delete_linked_originals(
                bucket, uid, None, real_gcs=storage.uses_real_gcs_bucket(bucket), review=rows
            )


def _current_report(work):
    rows = report(work, time.time())
    return rows if links.enabled() else None


async def _review_with_lease(db, lease):
    # The supervisor normally renews between sweeps. A shared page can use its entire 30-second lease.
    if (
        lease is not None
        and lease.seconds_left() <= 10
        and not await run_blocking(batch_serving_executor(), lease.acquire)
    ):
        clear_report()
        return
    review = asyncio.create_task(run_blocking(storage_executor, revisit_shared, db, datetime.now(timezone.utc)))
    try:
        while lease is not None:
            done, _ = await asyncio.wait([review], timeout=10)
            if done:
                break
            if not await run_blocking(batch_serving_executor(), lease.acquire):
                clear_report()
                break
    finally:
        # The account gate protects the outstanding page even if leadership changes.
        await review


async def sweep(lease=None, *, firestore_client=None):
    global _next_counts
    deadline = time.monotonic() + 4
    loaded = await run_blocking(storage_executor, _load_page, firestore_client)
    if loaded is None:
        return False
    db, work, page = loaded
    for index in range(0, len(page), 12):
        results = await asyncio.gather(
            *(run_blocking(storage_executor, reconcile, row, firestore_client=db) for row in page[index : index + 12]),
            return_exceptions=True,
        )
        for error in results:
            if isinstance(error, Exception):
                logger.warning('event=archive_followup outcome=retry exception_type=%s', type(error).__name__)
        if time.monotonic() >= deadline:
            break
    if time.monotonic() >= _next_counts:
        _next_counts = time.monotonic() + 600
        rows = await run_blocking(storage_executor, _current_report, work)
        if rows is not None and (lease is None or lease.seconds_left() > 0):
            publish_report(*rows)
            try:
                await _review_with_lease(db, lease)
            except Exception as error:
                logger.warning('event=archive_followup outcome=shared_retry exception_type=%s', type(error).__name__)
        else:
            clear_report()
    return bool(page)
