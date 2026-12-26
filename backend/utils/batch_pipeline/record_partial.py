"""Resumable partial admission on the real batch worker and projection path."""

from dataclasses import replace
from enum import StrEnum
import json
import logging
from google.api_core.exceptions import NotFound
from prometheus_client import Counter

from config import record_partial as config
from config.record_audio import require_record_audio_barrier
from utils.batch_pipeline import live_receipt_overlap
from utils.batch_pipeline.record_provider import admit_record_units
from database.batch_pipeline_policy import load_job_policy
from database.record_partial import continuation_refusal, next_page_allowance, renew_page_receipt, update_run
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.record_partial_audio import digest, inventory_digest, missing_units, union
from utils.batch_pipeline.scheduler import owner_key
from utils.batch_pipeline.source_audio import MAGIC, batch_timing_store
from utils.batch_pipeline.record_language import authorize_record_language, prove_manifest
from utils.executors import db_executor, storage_executor, run_blocking
from utils.other.storage import list_audio_chunks
from utils.observability.reasons import ReasonFamily, reason_label

logger = logging.getLogger(__name__)
RERUNS = Counter(
    'omi_record_audio_partial_reruns_total', 'Observed partial continuation outcomes', ['phase', 'outcome']
)


class PartialRerunOutcome(StrEnum):
    UNKNOWN = 'unknown'
    SCHEDULED = 'scheduled'
    COMPLETED = 'completed'
    UNCHANGED = 'unchanged'
    NO_NEW_AUDIO = 'no_new_audio'
    WAITING = 'waiting'
    RECEIPT_EXPIRED = 'receipt_expired'
    NEXT_PAGE = 'next_page'
    DAILY_LIMIT = 'daily_limit'
    STATE_CHANGED = 'state_changed'
    BOUNDED = 'bounded'
    RETRY = 'retry'
    PRIVACY_REFUSED = 'privacy_refused'
    BYOK_REFUSED = 'byok_refused'
    DISCARDED_REFUSED = 'discarded_refused'
    RETIRED = 'retired'


def event(outcome, *, late=False):
    # No identities, storage paths, exception messages or open labels.
    try:
        outcome = PartialRerunOutcome(outcome)
    except ValueError:
        outcome = PartialRerunOutcome.STATE_CHANGED
    phase = 'late' if late else 'initial'
    logger.info('event=record_partial_rerun phase=%s outcome=%s count=1', phase, outcome)
    RERUNS.labels(
        phase=phase, outcome=reason_label(ReasonFamily.RECORD_PARTIAL_RERUN, outcome, PartialRerunOutcome)
    ).inc()


def record_failure(error, *, privacy=False, run=None):
    bounded = str(error) in {
        'partial source budget exceeded',
        'partial unit budget exceeded',
        'partial coverage budget exceeded',
        'batch artifact exceeds bounded payload size',
        'speaker audio listing budget exhausted',
    }
    late = bool(run and (run.get('generation', 0) > 1 or run.get('complete')))
    event(
        (
            'privacy_refused'
            if privacy
            else 'byok_refused' if str(error) == 'partial BYOK excluded' else 'bounded' if bounded else 'retry'
        ),
        late=late,
    )


def seed_for(pending):
    return WorkItem(
        pending['segment_id'],
        pending['owner_id'],
        0,
        'record:pending',
        1,
        Priority.FRESH,
        conversation_id=pending['conversation_id'],
        privacy_generation=pending['privacy_generation'],
    )


def page_content(run, page=None):
    return digest([run['fingerprint'], run['generation'], run['page'] if page is None else page, run['plan_digest']])


def page_ledger(store, uid, content):
    return store.run(lambda tx: tx.get('content', f'{uid}/{content}'))


def next_page_allowed(store, units, now):
    return store.run(lambda tx: next_page_allowance(tx, units, now)) is not None


async def wait_for_pages(store, pending, run, ledgers, now, outcome):
    """Nothing to do for now. The open units of these pages still need their receipts, so keep those."""
    for page, ledger in ledgers.items():
        if ledger and config.receipt_expiring(ledger, now):
            content = page_content(run, page)
            await run_blocking(db_executor, renew_page_receipt, store, pending['owner_id'], content, now)
    event(outcome, late=run['generation'] > 1)
    # Without any receipt left nothing here changes by itself.
    return {'outcome': 'partial'} if any(ledgers.values()) else {'outcome': 'partial', 'page_receipt_expired': True}


def page_admitted(store, content, count):
    """Whether any unit of this page already exists. Unit identities derive from the page content."""
    return store.run(lambda tx: any(tx.get('jobs', digest([content, i])) for i in range(count)))


def unit_coverage(units):
    return [
        [round(start * 16000) + ref['start_frame'], round(start * 16000) + ref['start_frame'] + ref['frames']]
        for start, _, refs in units
        for ref in refs
    ]


async def finished_coverage(store, seed, previous, artifacts):
    """The finished units on the pages this run leaves unsettled.

    Their words are in the conversation and their own page charges them, so a new plan leaves them out. Only the units
    still without a result are planned again.
    """
    # The page a finished run stands on is behind its last one.
    unsettled = [
        n for n in (*previous.get('open_pages', []), previous['page']) if n * config.PAGE_UNITS < previous['units']
    ]
    if not unsettled:
        return []
    try:
        plan = await run_blocking(storage_executor, artifacts.load_record_plan, seed, previous['plan_uri'])
    except NotFound:
        # Without its plan nothing says which audio a unit was. Transcribing it twice is better than never.
        logger.warning('event=record_partial_restart outcome=plan_missing pages=%d', len(unsettled))
        return []
    if digest(plan) != previous['plan_digest']:
        raise ValueError('partial continuation changed')
    # An upload clears the fingerprint of the run, but the pages were admitted under the one in the plan.
    run = {**previous, 'fingerprint': plan['fingerprint']}
    finished = []
    for page in unsettled:
        content = page_content(run, page)
        ledger = await run_blocking(db_executor, page_ledger, store, seed.owner_id, content)
        done = set(ledger.get('processed_segment_ids') or [])
        units = plan['units'][page * config.PAGE_UNITS : (page + 1) * config.PAGE_UNITS]
        finished += [
            unit for i, unit in enumerate(units) if ledger.get('status') == 'completed' or digest([content, i]) in done
        ]
    return unit_coverage(finished)


async def prepare_run(store, pending, current, barrier, client, artifacts, units_reader, now):
    previous = pending.get('partial_run')

    def list_partial_chunks():
        return list_audio_chunks(
            pending['owner_id'],
            pending['conversation_id'],
            max_count=config.MAX_SOURCES,
            require_archive=True,
            source_metadata=True,
            strict_raw=True,
        )

    chunks = await run_blocking(storage_executor, list_partial_chunks)
    fingerprint = inventory_digest(chunks)
    refusal = await run_blocking(db_executor, continuation_refusal, store, pending)
    if refusal:
        event(refusal, late=bool(previous))
        return None
    if previous and previous.get('complete') and previous['fingerprint'] == fingerprint:
        changed_at = previous.get('inventory_changed_at', now)
        updated = {
            **previous,
            'inventory_changed_at': changed_at,
            'next_inventory_at': now + config.INVENTORY_POLL_SECONDS,
        }
        if now - changed_at >= config.INVENTORY_IDLE_SECONDS:
            updated['retired_at'] = now
        changed = await run_blocking(db_executor, update_run, store, pending, barrier, previous, updated, now=now)
        if changed and updated.get('retired_at'):
            event('retired', late=True)
            return None
        event('unchanged', late=True)
        return None
    seed = seed_for(pending)
    await run_blocking(db_executor, artifacts.authorize, seed)
    iterator = units_reader(
        pending['owner_id'],
        pending['conversation_id'],
        chunks,
        client,
        artifacts.key_for_owner(pending['owner_id']),
        partial=True,
    )
    coverage = (previous or {}).get('coverage', [])
    if previous and (finished := await finished_coverage(store, seed, previous, artifacts)):
        coverage = union([*coverage, *finished])

    def collect():
        try:
            return missing_units(iterator, coverage)
        finally:
            iterator.close()

    units, _ = await run_blocking(storage_executor, collect)
    plan = {'version': 1, 'fingerprint': fingerprint, 'units': units, 'prior_coverage': coverage}
    uri = await run_blocking(
        storage_executor,
        artifacts.stage_record_plan,
        seed,
        plan,
        record_lane_owner=pending['record_snapshot'].get('record_lane_owner'),
    )
    generation = int((previous or {}).get('generation', 0)) + 1
    run = {
        'fingerprint': fingerprint,
        'generation': generation,
        'page': 0,
        'units': len(units),
        'coverage': coverage,
        'plan_uri': uri,
        'plan_digest': digest(plan),
        'complete': not units,
        'inventory_changed_at': now,
        'next_inventory_at': now + config.INVENTORY_POLL_SECONDS,
    }
    changed = await run_blocking(
        db_executor,
        update_run,
        store,
        pending,
        barrier,
        previous,
        run,
        now=now,
        applied=not units,
    )
    event('scheduled' if changed and units else 'no_new_audio' if changed else 'state_changed', late=generation > 1)
    return run if changed else None


async def drain_partial(store, pending, current, client, artifacts, units_reader, *, now, provider_outbox_factory=None):
    if not config.enabled() or not pending.get('partial_coordinator'):
        raise ValueError('partial record barrier disabled')
    run = pending.get('partial_run')
    late = bool(run and (run.get('generation', 0) > 1 or run.get('complete')))
    if current.get('discarded'):
        event('discarded_refused', late=late)
        return {'outcome': 'partial'}
    _, policy = await run_blocking(db_executor, load_job_policy, store, pending['segment_id'])
    if policy is None or policy.provider_reason == 'byok':
        event('byok_refused' if policy is not None else 'state_changed', late=late)
        return {'outcome': 'partial'}
    barrier = require_record_audio_barrier(current)
    # An expired upload lease allows another verified upload, never a blind
    # inventory scan. Even an aged repair can only rearm the poll time.
    if run and 'retry_nonce' in run:
        return {'outcome': 'partial'}
    if pending.get('state') == 'partial_retired' or (
        run and run.get('complete') and now < run.get('next_inventory_at', 0)
    ):
        return {'outcome': 'partial'}
    if run and run.get('complete'):
        # Every serving replica can drain recordings. Claim this hourly poll
        # before listing so stale/concurrent scheduler snapshots do no IO.
        claimed = {**run, 'next_inventory_at': now + config.INVENTORY_POLL_SECONDS}
        if not await run_blocking(db_executor, update_run, store, pending, barrier, run, claimed, now=now):
            return {'outcome': 'partial'}
        pending = {**pending, 'partial_run': claimed}
    if not run or run.get('complete'):
        await prepare_run(store, pending, current, barrier, client, artifacts, units_reader, now)
        return {'outcome': 'partial'}
    content = page_content(run)
    uid, page = pending['owner_id'], run['page']
    ledger = await run_blocking(db_executor, page_ledger, store, uid, content)
    units_behind = run['units'] - (page + 1) * config.PAGE_UNITS
    next_units = min(config.PAGE_UNITS, units_behind)
    # Pages this run went past while some of their units had no result yet. They end the run together with its last page.
    open_pages = run.get('open_pages', [])
    unsettled = {}
    if ledger:
        for n in open_pages:
            earlier = await run_blocking(db_executor, page_ledger, store, uid, page_content(run, n))
            if earlier.get('status') != 'completed':
                unsettled[n] = earlier
        if ledger.get('status') != 'completed':
            unsettled[page] = ledger
        if unsettled:
            # A page that settled as partial waits for a few of its units. The audio behind it need not.
            if units_behind <= 0 or ledger.get('status') not in {'completed', 'partial'}:
                return await wait_for_pages(store, pending, run, unsettled, now, 'waiting')
            if not await run_blocking(db_executor, next_page_allowed, store, next_units, now):
                return await wait_for_pages(store, pending, run, unsettled, now, 'daily_limit')
    refusal = await run_blocking(db_executor, continuation_refusal, store, pending)
    if refusal:
        event(refusal, late=run['generation'] > 1)
        return {'outcome': 'partial'}
    if not ledger:
        # The content ledger expires before the units it admitted. Admission would refuse those units again,
        # but only after every manifest of the page was staged, so look before staging.
        count = min(config.PAGE_UNITS, run['units'] - run['page'] * config.PAGE_UNITS)
        if await run_blocking(db_executor, page_admitted, store, content, count):
            event('receipt_expired', late=run['generation'] > 1)
            return {'outcome': 'partial', 'page_receipt_expired': True}
    seed = seed_for(pending)
    plan = await run_blocking(storage_executor, artifacts.load_record_plan, seed, run['plan_uri'])
    if digest(plan) != run['plan_digest'] or plan['fingerprint'] != run['fingerprint']:
        raise ValueError('partial continuation changed')
    offset = run['page'] * config.PAGE_UNITS
    units = plan['units'][offset : offset + config.PAGE_UNITS]
    if not units:
        raise ValueError('partial page unavailable')
    if ledger:
        # An open page is not covered: a later inventory looks up which of its units finished (``finished_coverage``).
        settled = [n for n in (*open_pages, page) if n not in unsettled]
        covered = [unit for n in settled for unit in plan['units'][n * config.PAGE_UNITS : (n + 1) * config.PAGE_UNITS]]
        updated = {
            **run,
            'page': page + 1,
            'coverage': union([*run['coverage'], *unit_coverage(covered)]),
            'complete': units_behind <= 0,
            'next_inventory_at': now + config.INVENTORY_POLL_SECONDS,
        }
        updated.pop('open_pages', None)
        if unsettled:
            updated['open_pages'] = sorted(unsettled)
        changed = await run_blocking(
            db_executor,
            update_run,
            store,
            pending,
            barrier,
            run,
            updated,
            now=now,
            applied=bool(updated['complete']),
            completed_page=(ledger, content) if page not in unsettled else None,
            next_page_units=next_units if unsettled else 0,
        )
        outcome = 'state_changed' if not changed else 'next_page' if page in unsettled else 'completed'
        event(outcome, late=run['generation'] > 1)
        return {'outcome': 'partial'}
    await admit_page(
        store,
        pending,
        current,
        barrier,
        artifacts,
        plan,
        run,
        units,
        content,
        now,
        provider_outbox_factory=provider_outbox_factory,
    )
    return {'outcome': 'partial'}


async def admit_page(
    store, pending, current, barrier, artifacts, plan, run, units, content, now, *, provider_outbox_factory=None
):
    uid, cid = pending['owner_id'], pending['conversation_id']
    _, policy = await run_blocking(db_executor, load_job_policy, store, pending['segment_id'])
    if policy is None or policy.provider_reason == 'byok':
        event('byok_refused', late=run['generation'] > 1)
        return
    refusal = await run_blocking(db_executor, continuation_refusal, store, pending)
    if refusal:
        event(refusal, late=run['generation'] > 1)
        return
    row = pending['record_snapshot']
    from utils.batch_pipeline.language_receipt import auto_language_cohort

    protection, untrusted_pin = await authorize_record_language(
        store, artifacts, seed_for(pending), row.get('language')
    )
    receipt_enabled = untrusted_pin or auto_language_cohort(
        server_batch_only=row.get('server_batch_only') is True,
        client_platform=row.get('client_platform'),
        native_record=True,
        language=row.get('language'),
    )
    items = [
        WorkItem(
            digest([content, i]),
            uid,
            start,
            'record:pending',
            duration,
            Priority.FRESH,
            conversation_id=cid,
            privacy_generation=pending['privacy_generation'],
            requires_compute_admission=True,
            language_receipt_enabled=True if receipt_enabled else None,
        )
        for i, (start, duration, _) in enumerate(units)
    ]
    binding = ProjectionBinding(
        uid,
        'bp_' + content,
        content,
        tuple(item.segment_id for item in items),
        source=row.get('source') or 'omi',
        client_device_id=row.get('client_device_id'),
        client_platform=row.get('client_platform'),
        private_cloud_sync_enabled=True,
        target_conversation_id=cid,
        privacy_generation=pending['privacy_generation'],
        language=row.get('language'),
        data_protection_level=protection.level,
        record_origin=True,
        native_record=True,
        partial_record=True,
    )
    from utils.batch_pipeline.language_receipt import admission as language_admission_receipt

    staged, language_receipts = [], {}
    for item, (_, _, refs) in zip(items, units):
        context = {
            'owner_id': uid,
            'job_id': binding.job_id,
            'content_id': content,
            'segment_id': item.segment_id,
            'capture_at': item.capture_at,
            'source': binding.source,
            'should_lock': False,
            'client_device_id': binding.client_device_id,
            'client_platform': binding.client_platform,
            'conversation_id': cid,
            'stt_language': 'multi' if untrusted_pin else binding.language or '',
            'stt_language_evidence': 'declared',
            'stt_language_confidence': 1.0,
        }
        manifest = {
            'owner_id': uid,
            'conversation_id': cid,
            'capture_at': item.capture_at,
            'references': refs,
            'context': context,
        }
        if untrusted_pin or row.get('server_batch_only') is True:
            manifest = await prove_manifest(store, artifacts, item, manifest)
        if item.language_receipt_enabled:
            language_receipts[item.segment_id] = language_admission_receipt(manifest['context'])
        uri = await run_blocking(
            storage_executor,
            artifacts.stage_audio,
            item,
            MAGIC + json.dumps(manifest, separators=(',', ':')).encode(),
            record_origin=True,
            record_lane_owner=row.get('record_lane_owner'),
        )
        staged.append(replace(item, audio_uri=uri, timing_store=batch_timing_store(refs)))
    intake = {
        'owner_id': uid,
        'owner_key': owner_key(uid),
        'content_id': content,
        'conversation_id': cid,
        'segment_ids': list(binding.segment_ids),
        'total_files': sum(len(refs) for _, _, refs in units),
        'total_audio_seconds': sum(item.duration_seconds for item in items),
        'lane': 'fresh',
        'record_ranges': [{'start': item.capture_at, 'end': item.capture_at + item.duration_seconds} for item in items],
        'record_partial_parent': pending['segment_id'],
        'record_partial_generation': run['generation'],
        'record_partial_page': run['page'],
        'record_partial_content': content,
        **({'language_receipts': language_receipts} if language_receipts else {}),
        **({'server_batch_only': True} if row.get('server_batch_only') is True else {}),
    }
    live_receipt_proof = None
    if live_receipt_overlap.enabled() and live_receipt_overlap.live_candidate(row, binding):
        staged, live_receipt_proof = await run_blocking(
            storage_executor, live_receipt_overlap.prepare, store, artifacts, staged, binding, now, kind='live'
        )
    await run_blocking(
        db_executor,
        admit_record_units,
        store,
        staged,
        binding,
        now,
        namespace=store.namespace,
        policy=policy,
        provider_outbox_factory=provider_outbox_factory,
        require_artifacts=True,
        **({'live_receipt_proof': live_receipt_proof} if live_receipt_proof is not None else {}),
        record_barrier=barrier,
        intake=intake,
    )
