"""Bounded playback-metadata maintenance for the projection repair queue."""

from collections import Counter
from datetime import datetime, timezone
import logging

from prometheus_client import Counter as MetricCounter, Gauge

from google.api_core.exceptions import FailedPrecondition, NotFound

from config.batch_pipeline_projection_rebuild import enabled as durable_debt_enabled
from database import record_projection_rebuild as jobs
from database._client import get_firestore_client
from database.firestore_document_probe import FIRESTORE_BILLED_READS
from utils.batch_pipeline.record_projection_rebuild import has_retained_raw_conversation_objects, rebuild

logger = logging.getLogger(__name__)
MAX_PER_PASS = 128
READS_BEFORE_NEXT_MARKER = 800
DISPOSITIONS = MetricCounter('omi_projection_rebuild_dispositions', 'Projection marker outcomes', ['disposition'])
READS = Gauge('omi_projection_rebuild_pass_reads', 'Observed Firestore billed-equivalent reads for the pass')
MAX_COLLECTION_MARKERS = 10000
NO_OBJECTS_MAX_AGE_SECONDS = 7 * 86400
BACKLOG = Gauge('omi_projection_rebuild_marker_count', 'Bounded marker count; saturated at collection limit plus one')
EXACT_DEPTH = Gauge('omi_projection_rebuild_depth', 'Full queue count from the hourly census')
OLDEST = Gauge('omi_projection_rebuild_oldest_age_seconds', 'Age of the oldest scheduled request')
AT_CAPACITY = Gauge('omi_projection_rebuild_at_capacity', 'Marker collection exceeds its maintenance limit')
PRESSURE_BLOCKED = Gauge(
    'omi_projection_rebuild_pressure_blocked',
    'Observed empty-marker retirement blocked by producer fences under pressure',
)


def run(*, mode='apply', budget, firestore_client=None, report=None):
    if mode not in {'apply', 'plan'}:
        raise ValueError('invalid projection repair mode')
    if not durable_debt_enabled():
        return {'event': 'record_projection_rebuild', 'outcome': 'disabled'}
    client = firestore_client if firestore_client is not None else get_firestore_client()
    counts = Counter()
    report = report if report is not None else {}
    report.update(event='record_projection_rebuild', dispositions=counts, attempted=0)
    # One ordered field uses Firestore's automatic single-field index. Rotate
    # refused work to the tail so chronic failures cannot starve later markers.
    collection = client.collection(jobs.COLLECTION)
    started_reads = billed_reads()
    depth = collection.limit(MAX_COLLECTION_MARKERS + 1).count().get(timeout=budget.timeout(), retry=None)[0][0].value
    page = list(collection.order_by('requested_at').limit(MAX_PER_PASS).stream(timeout=budget.timeout(), retry=None))
    now = datetime.now(timezone.utc)
    requested = (page[0].to_dict() or {}).get('requested_at') if page else None
    at_capacity = depth > MAX_COLLECTION_MARKERS
    gauges = {
        'marker_count': depth,
        'oldest_age_seconds': max(0, (now - requested).total_seconds()) if isinstance(requested, datetime) else 0,
        'at_capacity': at_capacity,
    }
    report['gauges'] = gauges
    report['selected'] = min(len(page), MAX_PER_PASS)
    BACKLOG.set(depth)
    OLDEST.set(gauges['oldest_age_seconds'])
    AT_CAPACITY.set(at_capacity)
    PRESSURE_BLOCKED.set(0)
    for doc in page[:MAX_PER_PASS]:
        budget.check()
        if billed_reads() - started_reads >= READS_BEFORE_NEXT_MARKER:
            report['read_budget_reached'] = True
            break
        report['attempted'] += 1
        data = doc.to_dict() or {}
        uid, cid = data.get('owner_id'), data.get('conversation_id')
        try:
            valid = marker_matches(doc, data)
            if mode == 'plan':
                counts['due' if valid else 'invalid'] += 1
                continue
            if valid and jobs.retire_terminal(doc, uid, cid, client=client, timeout=budget.timeout()):
                counts['owner_gone'] += 1
                continue
            # A retry or an invalid marker must not monopolize the next page.
            attempt = doc.reference.update(
                {'requested_at': datetime.now(timezone.utc)},
                option=client.write_option(last_update_time=doc.update_time),
                timeout=budget.timeout(),
                retry=None,
            )
            if not valid or not isinstance(uid, str) or not isinstance(cid, str):
                counts['invalid'] += 1
                continue
            try:
                result = rebuild(uid, cid)
            except ValueError:
                # Strict raw validation refused a pack (e.g. capture frames that overlap by
                # seconds). That is deterministic: a retry cannot succeed, so it is a
                # disposition, not a pass error. The marker was already rotated above.
                result = 'raw_invalid'
            budget.check()
            if result == 'raw_invalid':
                # Playback built by another path (live Pusher skips invalid packs) settles the
                # debt; without it the marker stays, rotated, for a later fix.
                if _has_audio_files(uid, cid):
                    doc.reference.delete(
                        option=client.write_option(last_update_time=attempt.update_time),
                        timeout=budget.timeout(),
                        retry=None,
                    )
                    counts['raw_invalid_retired'] += 1
                else:
                    counts['raw_invalid'] += 1
                continue
            created = getattr(doc, 'create_time', None)
            old = isinstance(created, datetime) and (now - created).total_seconds() >= NO_OBJECTS_MAX_AGE_SECONDS
            retire_empty = result == 'no_objects' and old
            if retire_empty:
                if has_retained_raw_conversation_objects(uid, cid, timeout=budget.timeout()):
                    counts['deferred'] += 1
                    continue
                counts[
                    jobs.retire_empty(
                        uid, cid, observed_update_time=attempt.update_time, allow_legacy=True, firestore_client=client
                    )
                ] += 1
            elif result in (True, False, 'unchanged', 'wake_pending'):
                if result is True or result == 'wake_pending':
                    # Before retiring the debt: a repaired recording's conversation gains its player only
                    # through a v3 pass. A failed wake keeps the marker for the next pass.
                    _wake_v3(uid, cid)
                doc.reference.delete(
                    option=client.write_option(last_update_time=attempt.update_time),
                    timeout=budget.timeout(),
                    retry=None,
                )
                disposition = {True: 'rebuilt', False: 'owner_gone', 'wake_pending': 'wake_retried'}
                counts[disposition.get(result, 'unchanged')] += 1
            else:
                counts['deferred'] += 1
        except (FailedPrecondition, NotFound):
            counts['changed'] += 1  # Never clear a newer socket's debt.
        except Exception as error:
            logger.warning('event=projection_repair_marker_error exception_type=%s', type(error).__name__)
            budget.check()  # Let the hard deadline unwind the enclosing pass.
            counts['error'] += 1
    gauges['pressure_fenced_count'] = counts['producer_fenced'] if at_capacity else 0
    gauges['pressure_blocked'] = bool(at_capacity and counts['producer_fenced'] and not counts['retired_no_objects'])
    PRESSURE_BLOCKED.set(gauges['pressure_blocked'])
    report['outcome'] = 'error' if counts['error'] else 'capacity_exceeded' if at_capacity else 'ok'
    report['document_reads'] = billed_reads() - started_reads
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
    mode = 'apply' if standalone else config.settings()[3]
    budget = SweepBudget(seconds)
    report = {}
    started_reads = billed_reads()
    try:
        with budget.interrupt_io():
            return run(mode=mode, budget=budget, report=report)
    except BudgetExhausted:
        report.update(event='record_projection_rebuild', outcome='budget_exhausted')
        # Only terminal dispositions count as completed. An interrupted marker remains debt.
        report['interrupted'] = report.get('attempted', 0) - sum(report.get('dispositions', {}).values())
        report['unattempted'] = report['selected'] - report.get('attempted', 0) if 'selected' in report else None
        return report
    finally:
        report['document_reads'] = billed_reads() - started_reads
        READS.set(report['document_reads'])
        for outcome, count in report.get('dispositions', {}).items():
            DISPOSITIONS.labels(disposition=outcome).inc(count)


def _has_audio_files(uid: str, cid: str) -> bool:
    """One point read of the owner row's playback metadata."""
    from database import conversations as conversations_db

    row = conversations_db.get_conversation_raw_snapshot(uid, cid, field_paths=['audio_files', 'deleted'])
    return bool(row and not row.get('deleted') and row.get('audio_files'))


def _wake_v3(uid: str, cid: str) -> None:
    """Re-arm v3 for a repaired row; ``mark_pending`` skips anything that is not a live recording."""
    from utils.conversations.v3 import triggers as v3_triggers

    v3_triggers.changed(uid, cid)


def run_sweep(*, budget, client, report):
    """Walk one fixed cohort by ID, independent of writers and consumer rotation."""
    cursor = client.collection('record_projection_maintenance').document('terminal-sweep-v1')
    state = cursor.get(timeout=budget.timeout(), retry=None).to_dict() or {}
    report['scanned'] = 0
    if state.get('complete'):
        report['outcome'] = 'complete'
        return
    cutoff = state.get('cutoff') or datetime.now(timezone.utc)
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
    cursor.set({'cutoff': cutoff, 'after': after, 'complete': complete}, timeout=budget.timeout(), retry=None)
    report['outcome'] = 'complete' if complete else 'ok'
