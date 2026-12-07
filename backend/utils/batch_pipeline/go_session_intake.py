"""Submit decoded batches to the Go session log while preserving the Go ownership fence."""

from dataclasses import replace
from functools import partial


from config.batch_pipeline import Priority
from config.batch_pipeline_providers import provider_config
from config.go_batch import session_log_configured
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline import go_session
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.intake_support import (
    next_unit,
    select_intake_route,
    source_decode_context,
    sync_unavailable_response,
    start_response,
    upload_decoder,
)
from utils.capture.batch_coverage import covered_response
from utils.executors import db_executor, run_blocking, sync_executor
from utils.sync.legacy_dark import LegacySyncMode


def _refuse_denied_recording_policy(user):
    if account_recording_policy_denies(user):
        raise BatchPrivacyBlocked('recording_policy_changed')


async def admit_session_upload(
    uid,
    paths,
    decoder,
    pin,
    context,
    seed,
    policy,
    language,
    source,
    device,
    locked,
    lane,
    evidence,
    *,
    intake_context,
    store,
    vendor_table,
    unsupported,
    user,
):
    # Refused owners (E2EE, private cloud sync off) fail closed before staging.
    await run_blocking(db_executor, _refuse_denied_recording_policy, user)
    if unsupported or not session_log_configured():
        return sync_unavailable_response()
    route, provider, _ = select_intake_route(
        language,
        uid=uid,
        byok=False,
        policy=policy,
        mode=LegacySyncMode.DARK,
        vendor_table=vendor_table,
        store=store,
        priority=int(seed.priority),
        sync_predecessor=False,
    )
    if decoder is None:
        from utils.capture.batch_coverage import decode_for_intake

        decoder = partial(
            decode_for_intake,
            paths,
            uid=uid,
            context=source_decode_context(
                intake_context, device, source, locked, False, seed.conversation_id, False, None
            ),
            decoder=upload_decoder(uid, device, intake_context),
        )
    maximum = min(provider_config().max_unit_seconds, go_session.MAX_ADMISSION_UNIT_SECONDS)
    upload = await run_blocking(sync_executor, go_session.Upload, uid)
    try:
        iterator = decoder(maximum)
        try:
            while unit := await run_blocking(sync_executor, next_unit, iterator):
                capture = getattr(unit, 'stored_capture_at', None)
                if capture is None:
                    capture = unit.capture_at
                evidence_fields = {}
                if provider:
                    from config.batch_pipeline_vendor_failover import min_speech_seconds
                    from utils.batch_pipeline.recovery_disposition import inspect_audio

                    item = replace(seed, capture_at=capture, duration_seconds=unit.duration_seconds)
                    _, _, spans = await run_blocking(sync_executor, inspect_audio, item, unit.wav)
                    seconds = sum(span['end'] - span['start'] for span in spans)
                    evidence_fields = {
                        'vendor_spans': spans,
                        'vendor_skip': not spans or seconds < min_speech_seconds(),
                    }
                await run_blocking(
                    sync_executor,
                    upload.add,
                    unit.wav,
                    capture,
                    route.provider_service if provider else 'gpu',
                    {
                        'engine_epoch': pin.epoch,
                        'privacy_generation': context.generation,
                        'language': language or 'multi',
                        'source': source,
                        'client_device_id': device or '',
                        'conversation_id': seed.conversation_id or '',
                        'is_locked': locked,
                        'fresh': seed.priority == Priority.FRESH,
                        'untrusted_capture': bool(getattr(unit, 'recovery_id', None)),
                        **evidence_fields,
                    },
                )
        finally:
            if hasattr(iterator, 'close'):
                await run_blocking(sync_executor, iterator.close)
        if not upload:
            return covered_response()
        receipt = await run_blocking(sync_executor, upload.submit, len(paths), lane)
    finally:
        await run_blocking(sync_executor, upload.close)
    if evidence is not None and receipt['disposition'] == 'accepted':
        evidence.batch_accepted = True
    return start_response(
        {
            'job_id': receipt['upload_id'],
            'status': 'queued',
            'total_files': len(paths),
            'total_segments': len(upload),
            'poll_after_ms': 3000,
            'lane': lane,
        }
    )
