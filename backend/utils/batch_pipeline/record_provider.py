"""Canonical native record provider routing for unsupported languages and explicit Finish.

Durable capture admission outlives an allowlist rollback. Routing uses its
recorded language, never the current env or a learned primary-language hint.
"""

from dataclasses import replace
import logging

from config.batch_pipeline_finish import priority_finish_enabled
from config.policy import kill_switch
from config.server_batch import UNSUPPORTED
from config.stt_provider_policy import normalized_stt_language, soniox_accepts_language_hint
from config.record_drain import record_intake_priority
from database.batch_pipeline_intake import admit
from database import native_finish_transcript
from utils.batch_pipeline.language_metrics import record_route
from utils.batch_pipeline.provider_stt_admission import SttRoute, provider_enqueue, resolve_route
from utils.batch_pipeline.route_selection import select_route

logger = logging.getLogger(__name__)

# Recordings in these languages start on the vendor the served route table names, as uploads do.
# Every other language Parakeet cannot serve still starts on Modulate here, whatever its row says.
TABLE_ROUTED_LANGUAGES = frozenset({'he'})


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


def native_finish_route(uid, row):
    """Select the canonical vendor lane only for an explicit, complete native Finish."""
    if not row.get('v3_native_manual_stop') or row.get('record_audio_partial'):
        return None
    language = normalized_stt_language(row.get('language'))
    # A missing dispatcher leaves supported audio on the durable GPU queue.
    # Only an explicit rollback may consult the old Soniox rollout.
    if priority_finish_enabled():
        if not eligible(row):
            return None
        route = resolve_route('multi' if language == 'auto' else language)
        if route.stt_route == 'parakeet':
            return route
        if language in UNSUPPORTED and soniox_accepts_language_hint(language):
            return replace(route, provider_service='soniox')
        return None

    if language not in {'', 'multi'} and not soniox_accepts_language_hint(language):
        return None
    # Parakeet-capable and auto languages keep the idle GPU lane, as automatic captures do.
    if language not in UNSUPPORTED and kill_switch('BATCH_NATIVE_FINISH_PARAKEET_FIRST_ENABLED', log=False):
        return None
    from utils.conversations.v3 import fast_finish, fast_finish_soniox

    if not fast_finish.enabled(uid) or not fast_finish_soniox.first(uid):
        return None
    start, end = row.get('started_at'), row.get('finished_at')
    if not start or not end:
        return None
    seconds = (end - start).total_seconds()
    if not 0 < seconds <= fast_finish.LONG_MAX_CHUNKS * fast_finish.CHUNK_SECONDS:
        return None
    if seconds > fast_finish.MAX_SECONDS and not fast_finish.long_admitted(uid):
        return None
    logger.info('event=batch_native_finish_route provider=soniox')
    return SttRoute('provider', 'none', 'soniox', language or 'multi')


def _vendor_route(uid, language, policy):
    byok = policy.provider_reason == 'byok'
    if language in TABLE_ROUTED_LANGUAGES:
        # Never raises; a kill switch, an owner outside the cohort or an unusable table answers Modulate.
        return select_route(
            language, byok=byok, uid=uid, batch_percent=policy.batch_percent, vendor_eligible=True
        ).route
    return resolve_route(language, byok=byok)


def admit_record_units(
    store, items, binding, now, *, policy, provider_outbox_factory=None, finish_route=None, direct=False, **kwargs
):
    language = normalized_stt_language(binding.language)
    route = finish_route if finish_route is not None and binding.native_record and not binding.partial_record else None
    gpu = route.stt_route == 'parakeet' if route else language not in UNSUPPORTED
    if getattr(binding, 'native_record', False):
        # Both full captures and partial pages pass the canonical barrier.
        # Admission rechecks that exact finish snapshot transactionally.
        # Demote old units before queueing; never promote a caller's priority.
        priority = record_intake_priority((kwargs.get('record_barrier') or {}).get('finished_at'), now, gpu=gpu)
        items = [replace(item, priority=max(item.priority, priority)) for item in items]
    if gpu:
        return admit(store, items, binding, now, policy=policy, **kwargs)
    # Canonical vendor jobs keep the ordinary privacy, funding, merge and all-sibling proof.
    if route is None:
        route = _vendor_route(binding.owner_id, language, policy)
    if policy.provider_reason == 'byok' and route.provider_reason != 'byok':
        route = replace(route, provider_reason='byok')
    if provider_outbox_factory is None:
        raise ValueError('native provider outbox factory required')
    outbox = provider_outbox_factory()
    wakes = {}
    policy = replace(
        policy,
        stt_route=route.stt_route,
        provider_reason=route.provider_reason,
        provider_service=route.provider_service,
    )
    result = admit(
        store,
        [replace(item, requires_compute_admission=False) for item in items],
        binding,
        now,
        policy=policy,
        enqueue=provider_enqueue(route, outbox, wakes, native_record=True, **({'rescue_after': 60} if direct else {})),
        **kwargs,
    )
    # The outbox row commits atomically with the job and binding. A failed wake
    # is swept later, exactly as for ordinary C8 upload admission.
    for row_id, wake_token in wakes.items():
        try:
            outbox.wake(row_id, wake_token)
        except Exception as error:
            logger.warning(
                'event=batch_provider_stt action=wake outcome=deferred exception_type=%s', type(error).__name__
            )
    if wakes:
        record_route('intake', language, 'multilingual')
    return result
