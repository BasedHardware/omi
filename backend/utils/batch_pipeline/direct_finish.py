"""First attempt on the canonical native units. A lost process leaves recoverable leases."""

import asyncio
import logging
import os
import time
from contextlib import nullcontext

import httpx
from prometheus_client import Counter

from config.server_batch import SUPPORTED
from config.stt_provider_policy import normalized_stt_language
from database import batch_privacy_cert, native_finish_transcript
from database.batch_pipeline_policy import check_unit_privacy, stage_in_transaction
from database.batch_privacy_attempt import with_batch_privacy_attempt
from utils.batch_pipeline import admission
from utils.batch_pipeline.contracts import WorkItem, WorkResult
from utils.batch_pipeline.language_receipt import observation
from utils.batch_pipeline.queue_transaction import unlink_ready_in_transaction
from utils.batch_pipeline.recovery_disposition import inspect_audio
from utils.batch_pipeline.recovery_recognizers import canonical_wav, validate_response, words_payload
from utils.batch_pipeline.scheduler import Scheduler, lease_job
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor

logger = logging.getLogger(__name__)
ATTEMPTS = Counter('omi_batch_pipeline_direct_finish_units', 'Native Finish unit attempts', ['route', 'outcome'])


def socket_path():
    return os.getenv('OMI_FINISH_SOCKET', '').strip()


def eligible(row):
    return (
        native_finish_transcript.identity(row) is not None
        and native_finish_transcript.matches_seal(row, [])
        and row.get('status') == 'completed'
        and row.get('finished_at')
        and row.get('recording') is True
        and row.get('private_cloud_sync_enabled') is True
        and row.get('data_protection_level', 'enhanced') in ('standard', 'enhanced')
        and not any(row.get(key) for key in ('discarded', 'is_locked', 'uses_custom_stt'))
    )


def claim(tx, item, intent):
    """Compete with a normal pull, never take a lease from another worker or replay."""
    sid = item.segment_id
    job = tx.get('jobs', sid)
    if (
        job.get('state') != 'ready'
        or job.get('attempt') != 0
        or not job.get('requires_compute_admission')
        or job.get('audio_uri') != item.audio_uri
        or job.get('owner_id') != item.owner_id
        or job.get('privacy_generation') != item.privacy_generation
        or job.get(native_finish_transcript.UNIT_IDENTITY) != intent
    ):
        return None
    row = tx.get('conversations', f'{item.owner_id}/{item.conversation_id}')
    if (
        not eligible(row)
        or native_finish_transcript.identity(row) != intent
        or not native_finish_transcript.matches_seal(row, [job])
    ):
        return None
    check_unit_privacy(tx, job)
    stage_in_transaction(tx, job, 'scheduler')
    if not unlink_ready_in_transaction(tx, job):
        return None
    job['next'] = ''
    token = lease_job(job, time.time())
    tx.put('jobs', sid, job)
    return token


def gpu_payload(response, language, duration, spans):
    # As in parakeet_prerecorded: v2 segments carry text, clocks and speaker attribution.
    if not isinstance(response.get('text'), str) or not isinstance(response.get('segments'), list):
        raise ValueError('invalid GPU envelope')
    raw = [
        {'timestamp': [s['start'], s['end']], 'speaker': s.get('speaker') or 'SPEAKER_00', 'text': s['text']}
        for s in response['segments']
    ]
    words, language = validate_response((raw, language), duration, spans, multilingual=False)
    return words_payload(duration, spans, words, language)


def transcribe(store, item, inspected, language, path):
    pcm, duration, spans = inspected
    with httpx.Client(transport=httpx.HTTPTransport(uds=path), timeout=18) as client:
        with batch_privacy_cert.precall_for_item(store, item):
            response = client.post('http://apid/finish', content=canonical_wav(pcm))
        response.raise_for_status()
    return gpu_payload(response.json(), language, duration, spans)


async def gpu(store, artifacts, item, intent, language, path, *, funding=None):
    if normalized_stt_language(language) not in SUPPORTED:
        return 'language_unproven'
    sid = item.segment_id
    token = await run_blocking(db_executor, store.run, lambda tx: claim(tx, item, intent))
    if not token:
        return 'not_claimed'
    queue = Scheduler(store)
    completed = False
    try:
        audio = await run_blocking(storage_executor, artifacts.fetch_audio, item)
        inspected = await run_blocking(sync_executor, inspect_audio, item, audio)
        if not inspected[2]:
            # A CPU VAD miss cannot close the recording as silent. Let the GPU worker check.
            return 'vad_unproven'
        # Funding decisions are serial per owner even when GPU calls overlap.
        async with funding or nullcontext():
            grant = await admission.authorize(store, [{'segment_id': sid, 'token': token}])
        if sid not in grant['allowed']:
            return 'denied'
        payload = await run_blocking(sync_executor, transcribe, store, item, inspected, language, path)
        receipt = observation(language, 'parakeet', payload['words']) if item.language_receipt_enabled else None
        uri = await run_blocking(storage_executor, artifacts.persist_result, item, payload, record_origin=True)
        result = WorkResult(sid, uri, language_receipt=receipt)
        completed = await run_blocking(db_executor, queue.complete, result, token, time.time())
        return 'complete' if completed else 'fenced'
    finally:
        if not completed:
            await run_blocking(db_executor, queue.release, sid, token, time.time())


async def dispatch(store, artifacts, items: list[WorkItem], current, languages, route, path):
    """No writes to recordings here. Ordered merge and projection own every receipt."""
    from utils.batch_pipeline.serving import serving_for_stage
    from utils.sync.stage import current_stage

    provider = route.stt_route == 'provider'
    label = 'soniox' if provider else 'parakeet'
    intent = native_finish_transcript.identity(current)
    slots = asyncio.Semaphore(4)
    funding = asyncio.Lock()

    async def run(item):
        async with slots:
            try:
                if provider:
                    from utils.batch_pipeline.provider_stt import ProviderSttStage, transcribe_finish
                    from utils.batch_pipeline.route_selection import serving_health

                    stage = ProviderSttStage(store, artifacts, health=serving_health(), stt=transcribe_finish)
                    result = await run_blocking(sync_executor, stage.run, item.segment_id)
                    outcome = 'returned' if result.outcome == 'done' else 'deferred'
                else:
                    outcome = await gpu(
                        store, artifacts, item, intent, languages[item.segment_id], path, funding=funding
                    )
            except Exception as error:
                logger.warning('event=direct_finish outcome=recover exception_type=%s', type(error).__name__)
                outcome = 'recover'
            ATTEMPTS.labels(label, outcome).inc()

            return outcome

    outcomes = await asyncio.gather(*(run(item) for item in items))
    if all(outcome in ('complete', 'returned') for outcome in outcomes):
        from utils.conversations.v3 import finish_stream

        await run_blocking(db_executor, finish_stream.mark_route, items[0].owner_id, items[0].conversation_id, label)
    service = await run_blocking(sync_executor, serving_for_stage, current_stage())
    await service.drain_settled_async(items[0].owner_id)


@with_batch_privacy_attempt
async def kick(uid, cid):
    """After finalization commits, try the exact pending recording without waiting for a drain tick."""
    from config.record_audio import record_identity, require_record_audio_barrier
    from config.record_drain import record_drain_lease_seconds
    from database.outbox import OutboxKind, outbox_for
    from utils.batch_pipeline import live
    from utils.batch_pipeline.serving import serving_for_stage
    from utils.sync.stage import current_stage

    _, segment = record_identity(uid, cid)

    def take(tx):
        row = tx.get('conversations', f'{uid}/{cid}')
        if not eligible(row):
            return None
        require_record_audio_barrier(row)
        pending = tx.get('jobs', segment)
        if pending.get('owner_id') != uid or pending.get('conversation_id') != cid:
            return None
        if live.claim_record(tx, segment, record_drain_lease_seconds()):
            return pending
        return None

    try:
        service = await run_blocking(sync_executor, serving_for_stage, current_stage())
        store = service.store
        pending = await run_blocking(db_executor, store.run, take)
        if pending:
            await live.admit_recording(
                store, pending, provider_outbox_factory=lambda: outbox_for(OutboxKind.PROVIDER_STT)
            )
    except Exception as error:
        # No alternative writer. The durable lease becomes eligible for the normal drain.
        logger.warning('event=direct_finish outcome=kick_deferred exception_type=%s', type(error).__name__)
