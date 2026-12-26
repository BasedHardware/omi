"""Resumable partial admission on the real batch worker and projection path."""

from dataclasses import replace
from enum import StrEnum
import json
import logging
from prometheus_client import Counter

from config import record_partial as config
from config.record_audio import require_record_audio_barrier
from utils.batch_pipeline import live_receipt_overlap
from utils.batch_pipeline.record_provider import admit_record_units
from database.batch_pipeline_policy import load_job_policy
from database.record_partial import continuation_refusal, next_page_turn, renew_page_receipt, update_run
from database import record_repair_hold as repair_hold
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.record_partial_audio import digest, inventory_digest, missing_units, union
from utils.batch_pipeline.scheduler import owner_key
from utils.batch_pipeline.source_audio import MAGIC, batch_timing_store
from utils.batch_pipeline.record_language import authorize_record_language, prove_manifest
from utils.executors import db_executor, storage_executor, run_blocking
from utils.other.storage import list_audio_chunks
from utils.observability.reasons import ReasonFamily, reason_label
from google.api_core.exceptions import NotFound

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


def page_content(run):
    return digest([run['fingerprint'], run['generation'], run['page'], run['plan_digest']])


def page_ledgers(store, uid, contents):
    return store.run(lambda tx: [tx.get('content', f'{uid}/{content}') for content in contents])


def next_page_allowed(store, pending, units, now):
    return store.run(lambda tx: next_page_turn(tx, pending, pending['partial_run'], units, now))


async def wait_for_pages(store, pending, run, ledgers, now, outcome):
    """Nothing to do for now. The open units of these pages still need their receipts, so keep those."""
    for content, ledger in ledgers.items():
        if ledger and config.receipt_expiring(ledger, now):
            await run_blocking(db_executor, renew_page_receipt, store, pending['owner_id'], content, now)
    # A page without its receipt never settles, so neither does the run. The alert omi-record-partial-receipt-expired
    # reads this outcome, so it goes first.
    event(outcome if all(ledgers.values()) else 'receipt_expired', late=run['generation'] > 1)
    if outcome == 'waiting' and not any(ledgers.values()):
        # Nothing here changes by itself.
        return {'outcome': 'partial', 'page_receipt_expired': True}
    return {'outcome': 'partial'}


async def admitted_page(store, seed, previous, artifacts):
    """The page a restarted run stands on: its content, ledger and units. None if it was never admitted.

    No page is admitted once an upload has restarted the run, so the answer cannot change while the new plan is made.
    """
    if previous['page'] * config.PAGE_UNITS >= previous['units']:
        return None
    try:
        plan = await run_blocking(storage_executor, artifacts.load_record_plan, seed, previous['plan_uri'])
    except NotFound:
        # Without its plan nothing says which audio the page has. Transcribing it twice is better than never.
        logger.warning('event=record_partial_restart outcome=plan_missing')
        return None
    if digest(plan) != previous['plan_digest']:
        raise ValueError('partial continuation changed')
    # An upload clears the fingerprint of the run, but the page was admitted under the one in the plan.
    content = page_content({**previous, 'fingerprint': plan['fingerprint']})
    [ledger] = await run_blocking(db_executor, page_ledgers, store, seed.owner_id, [content])
    offset = previous['page'] * config.PAGE_UNITS
    return (content, ledger, plan['units'][offset : offset + config.PAGE_UNITS]) if ledger else None


def page_admitted(store, content, count):
    """Whether any unit of this page already exists. Unit identities derive from the page content."""
    return store.run(lambda tx: any(tx.get('jobs', digest([content, i])) for i in range(count)))


def unit_coverage(units):
    return [
        [round(start * 16000) + ref['start_frame'], round(start * 16000) + ref['start_frame'] + ref['frames']]
        for start, _, refs in units
        for ref in refs
    ]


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
    open_pages = list((previous or {}).get('open_pages', []))
    waiting_since, new_sound, granted = now, True, 0
    if previous:
        # A unit belongs to one page for good. Its page charges it, and a held unit waits there for its release.
        page = await admitted_page(store, seed, previous, artifacts)
        if page:
            content, ledger, admitted = page
            coverage = union([*coverage, *unit_coverage(admitted)])
            if ledger.get('status') != 'completed':
                open_pages.append(content)
        else:
            # The allowance it took is still its own, or frequent uploads would use up the day without a page.
            granted = previous.get('granted', 0)
        if (previous['page'] + bool(page)) * config.PAGE_UNITS < previous['units']:
            waiting_since = previous.get('waiting_since', pending.get('enqueued_at', now))
            # Audio that waited behind a page goes on waiting. Only a first page that was about to go in still may.
            new_sound = not page and previous['page'] == 0 and previous.get('new_sound', False)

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
        'complete': not units and not open_pages,
        'open_pages': open_pages,
        'waiting_since': waiting_since,
        'new_sound': new_sound,
        'granted': granted,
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
        applied=not units and not open_pages,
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
    if await run_blocking(db_executor, repair_hold.is_held, pending['owner_id'], pending['conversation_id']):
        event('state_changed', late=late)
        return {'outcome': 'held'}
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
    # Pages passed while some of their units had no result yet, of this plan and of earlier ones. The run ends with them.
    open_pages = run.get('open_pages', [])
    *earlier, ledger = await run_blocking(db_executor, page_ledgers, store, pending['owner_id'], [*open_pages, content])
    unsettled = {n: found for n, found in zip(open_pages, earlier) if found.get('status') != 'completed'}
    # A new plan without a unit of its own only waits for the open pages it took over.
    planned = run['units'] > run['page'] * config.PAGE_UNITS
    page_units = min(config.PAGE_UNITS, run['units'] - run['page'] * config.PAGE_UNITS)
    units_behind = run['units'] - (run['page'] + 1) * config.PAGE_UNITS
    next_units = min(config.PAGE_UNITS, units_behind)
    if ledger and ledger.get('status') != 'completed':
        unsettled[content] = ledger
    owed = 0
    if unsettled and (ledger or not planned):
        # A page that settled as partial waits for a few of its units. The audio behind it need not.
        if units_behind <= 0 or ledger.get('status') not in {'completed', 'partial'}:
            return await wait_for_pages(store, pending, run, unsettled, now, 'waiting')
        if not await run_blocking(db_executor, next_page_allowed, store, pending, next_units, now):
            return await wait_for_pages(store, pending, run, unsettled, now, 'daily_limit')
    elif unsettled and not (run['page'] == 0 and run.get('new_sound')):
        # Not admitted yet. After an upload the first page of the new plan holds audio that waited, so it needs a turn like
        # any other. A page that already has one still stops at a limit of 0.
        if any(found and found.get('status') != 'partial' for found in unsettled.values()):
            return await wait_for_pages(store, pending, run, unsettled, now, 'waiting')
        owed = max(0, page_units - run.get('granted', 0))
        if not (
            await run_blocking(db_executor, next_page_allowed, store, pending, owed, now)
            if owed
            else config.next_page_daily_units(now)
        ):
            return await wait_for_pages(store, pending, run, unsettled, now, 'daily_limit')
    refusal = await run_blocking(db_executor, continuation_refusal, store, pending)
    if refusal:
        event(refusal, late=run['generation'] > 1)
        return {'outcome': 'partial'}
    if owed:
        granted = {**run, 'granted': page_units}
        changed = await run_blocking(
            db_executor, update_run, store, pending, barrier, run, granted, now=now, next_page_units=owed
        )
        event('next_page' if changed else 'state_changed', late=run['generation'] > 1)
        return {'outcome': 'partial'}
    if planned and not ledger:
        # The content ledger expires before the units it admitted. Admission would refuse those units again,
        # but only after every manifest of the page was staged, so look before staging.
        if await run_blocking(db_executor, page_admitted, store, content, page_units):
            return await wait_for_pages(store, pending, run, {**unsettled, content: {}}, now, 'waiting')
    seed = seed_for(pending)
    plan = await run_blocking(storage_executor, artifacts.load_record_plan, seed, run['plan_uri'])
    if digest(plan) != run['plan_digest'] or plan['fingerprint'] != run['fingerprint']:
        raise ValueError('partial continuation changed')
    offset = run['page'] * config.PAGE_UNITS
    units = plan['units'][offset : offset + config.PAGE_UNITS]
    if planned and not units:
        raise ValueError('partial page unavailable')
    if ledger or not planned:
        updated = {
            **run,
            'page': run['page'] + planned,
            # An open page is covered too: no later plan may take its units again.
            'coverage': union([*run['coverage'], *unit_coverage(units)]),
            'open_pages': list(unsettled),
            'granted': next_units if unsettled else 0,
            'complete': units_behind <= 0,
            'next_inventory_at': now + config.INVENTORY_POLL_SECONDS,
        }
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
            completed_page=(ledger, content) if ledger and content not in unsettled else None,
            next_page_units=next_units if unsettled else 0,
        )
        outcome = 'state_changed' if not changed else 'next_page' if content in unsettled else 'completed'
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
