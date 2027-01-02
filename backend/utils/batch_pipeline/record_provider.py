"""Canonical native record provider routing for unsupported languages and explicit Finish.

Durable capture admission outlives an allowlist rollback. Routing uses its
recorded language, never the current env or a learned primary-language hint.
"""

from dataclasses import replace
import logging

from config.batch_pipeline_vendor_routing import paid_soniox_first_enabled, vendor_routing_enabled
from config.policy import kill_switch
from config.server_batch import AUTO_LANGUAGES, UNSUPPORTED
from config.stt_provider_policy import normalized_stt_language, soniox_accepts_language_hint
from config.record_drain import record_intake_priority
from database.batch_pipeline_intake import admit
from utils.batch_pipeline.language_metrics import record_route
from utils.batch_pipeline.provider_stt_admission import SttRoute, provider_enqueue, resolve_route
from utils.batch_pipeline.route_selection import VendorTier, log_vendor_start, route_allowed, select_route
from utils.batch_pipeline.vendor_route_contracts import GPU, route_capable
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# Recordings in these languages start on the vendor the served route table names, as uploads do.
# Other vendor recordings use Modulate unless the paid/trial preference applies.
TABLE_ROUTED_LANGUAGES = frozenset({'he'})


def native_finish_route(uid, row):
    """Select the canonical vendor lane only for an explicit, complete native Finish."""
    if not row.get('v3_native_manual_stop') or row.get('record_audio_partial'):
        return None
    language = normalized_stt_language(row.get('language'))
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


def paid_vendor_language(language, tier):
    # The capture allowlist (UNSUPPORTED) omits vendor-only declarations such as yue and und.
    # Never broaden capture eligibility or move automatic captures off their language proof path.
    return (
        tier is VendorTier.PAID_TRIAL
        and normalized_stt_language(language) not in AUTO_LANGUAGES
        and not route_capable(GPU, language)
        and paid_soniox_first_enabled()
        and vendor_routing_enabled()
    )


def _vendor_route(uid, language, policy, tier, paid_vendor):
    byok = policy.provider_reason == 'byok'
    if paid_vendor or language in TABLE_ROUTED_LANGUAGES:
        # Never raises; a kill switch, an owner outside the cohort or an unusable table answers Modulate.
        return select_route(
            language, byok=byok, uid=uid, batch_percent=policy.batch_percent, vendor_eligible=True, tier=tier
        ).route
    return resolve_route(language, byok=byok)


def admit_record_units(
    store,
    items,
    binding,
    now,
    *,
    policy,
    provider_outbox_factory=None,
    finish_route=None,
    tier=VendorTier.UNKNOWN,
    **kwargs
):
    language = normalized_stt_language(binding.language)
    route = finish_route if finish_route is not None and binding.native_record and not binding.partial_record else None
    paid_vendor = paid_vendor_language(language, tier)
    gpu = route is None and language not in UNSUPPORTED and not paid_vendor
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
        route = _vendor_route(binding.owner_id, language, policy, tier, paid_vendor)
    elif paid_vendor and not route_allowed(route.provider_service):
        # Explicit Finish already chose Soniox. Keep its chunking but respect the admission breaker.
        route = resolve_route(language, byok=policy.provider_reason == 'byok')
        record_fallback(
            component='stt_selection',
            from_mode='soniox',
            to_mode=route.provider_service,
            reason='unavailable',
            outcome='degraded',
        )
    log_vendor_start('native', tier, route)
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
        enqueue=provider_enqueue(route, outbox, wakes, native_record=True),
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
