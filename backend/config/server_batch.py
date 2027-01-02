"""Platform-scoped, consented server batch capture with separate auto-language admission."""

import math
import os
import re
from collections.abc import Mapping
from datetime import datetime, timezone

from config import listen_reconnect
from config.capture_retention import RETAINED_AT
from config.audio_outbox import enabled as audio_outbox_enabled
from config.policy import cohort_bucket
from config.policy.batch import parse_percent
from config.rollout_cohorts import in_rollout_cohort
from config.stt_provider_policy import (
    MODULATE_SUPPORTED_LANGUAGES,
    PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL,
    normalized_stt_language,
    canonical_language,
)

MARKER = 'server_batch_only'
PREVIEW_CUSTODY_MARKER = 'listen_preview_batch_custody'
AUTO_LANGUAGES = frozenset({'', 'auto', 'multi'})
SUPPORTED = PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL['nvidia/parakeet-tdt-0.6b-v3'] - {'multi'}
AUTO_COHORT_SALT = 'server_batch_auto_language_v1'
WEB_COHORT_SALT = 'server_batch_web_v1'
# Fixed policy vocabulary, independent of operator input; Japanese is measured
# but can never enter the experiment.
UNSUPPORTED = MODULATE_SUPPORTED_LANGUAGES - SUPPORTED - AUTO_LANGUAGES


def unsupported_languages() -> frozenset[str]:
    codes = {
        normalized_stt_language(code.strip()) for code in os.getenv('SERVER_BATCH_UNSUPPORTED_LANGUAGES', '').split(',')
    }
    return frozenset(codes & UNSUPPORTED - {'ja'})


def bounded_language(language: str | None) -> str:
    code = normalized_stt_language(language)
    return code if code in UNSUPPORTED else 'other'


def undeclared(host) -> bool:
    params = getattr(getattr(host.request, 'websocket', None), 'query_params', None)
    return isinstance(params, Mapping) and 'language' not in params


def request_language(host) -> str:
    # FastAPI's English default is a live compatibility choice, not a user
    # declaration and never permission to label retained audio English.
    return '' if undeclared(host) else normalized_stt_language(getattr(host.request, 'language', None))


def capture_language(host):
    return 'multi' if request_language(host) in AUTO_LANGUAGES else host.language


def continuation_language(host, capture: Mapping | None = None):
    if request_language(host) in AUTO_LANGUAGES:
        if capture is None:
            return None  # Find the prior pointer before validating its owner/language.
        if owned(capture) and language_compatible(capture, request_language(host)):
            return capture.get('language')
    return getattr(host, 'language', None)


def auto_selected(owner_id: str, platform: str | None) -> bool:
    percent = parse_percent(os.getenv('SERVER_BATCH_ONLY_AUTO_LANGUAGE_PERCENT', '0'))
    return bool(
        platform in {'ios', 'android', 'web'}
        and owner_id
        and percent > 0
        and cohort_bucket(owner_id, AUTO_COHORT_SALT) < percent
    )


def enabled() -> bool:
    return os.getenv('SERVER_BATCH_ONLY_ENABLED', 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def manual_end_marker_enabled() -> bool:
    """Kill switch: a user finish of an audio-only v3 recording stores the manual-end cut for its later transcript."""
    return os.getenv('CONVERSATIONS_V3_BATCH_MANUAL_END', 'on').strip().lower() not in {'false', '0', 'off', 'no'}


def selected(owner_id: str, platform: str | None, source: str | None) -> bool:
    if source == 'phone_call':
        return False
    platform = platform or ('macos' if source == 'desktop' else None)
    if platform in {'ios', 'android'}:
        percent = parse_percent(os.getenv('SERVER_BATCH_ONLY_MOBILE_PERCENT', '0'))
        return bool(owner_id and percent > 0 and cohort_bucket(owner_id, '') < percent)
    if platform == 'web':
        percent = parse_percent(os.getenv('SERVER_BATCH_ONLY_WEB_PERCENT', '0'))
        return bool(owner_id and percent > 0 and cohort_bucket(owner_id, WEB_COHORT_SALT) < percent)
    platforms = {
        value.strip().lower() for value in os.getenv('SERVER_BATCH_ONLY_PLATFORMS', 'macos,windows').split(',')
    }
    return platform in {'macos', 'windows', 'linux'} and platform in platforms and source == 'desktop'


def eligible(
    capture: Mapping, owner_id: str, *, batch_admitted: bool = False, preview_continuation: bool = False
) -> bool:
    """Desktop and web use their own admission; mobile stays nested in batch."""
    external = capture.get('external_data') or {}
    if not (
        audio_outbox_enabled()
        and os.getenv('HOSTED_PUSHER_API_URL')
        and capture.get('private_cloud_sync_enabled')
        and not capture.get('uses_custom_stt')
        and not any(capture.get(key) for key in ('deleted', 'discarded', 'is_locked'))
        and not external.get('onboarding_session_id')
        and capture.get('data_protection_level', 'enhanced') in {'standard', 'enhanced'}
    ):
        return False
    language = normalized_stt_language(capture.get('language'))
    if preview_continuation:
        # A promoted preview was admitted independently of batch rollout percentages.
        return capture.get('source') != 'phone_call' and language in SUPPORTED | AUTO_LANGUAGES
    return bool(
        enabled()
        and selected(owner_id, capture.get('client_platform'), capture.get('source'))
        and (capture.get('client_platform') not in {'ios', 'android'} or batch_admitted)
        and (
            language in SUPPORTED | unsupported_languages()
            or (language in AUTO_LANGUAGES and auto_selected(owner_id, capture.get('client_platform')))
        )
    )


def owned(capture: Mapping) -> bool:
    """A durable admission survives a policy rollback until batch finishes."""
    return bool(
        capture.get('record_lane_owner') == 'batch_live_v1'
        and (capture.get(MARKER) is True or (capture.get('external_data') or {}).get(MARKER) is True)
    )


def has_retained_audio(capture: Mapping) -> bool:
    # Archive writes stamp these bounds with durable audio. Projection owns has_content.
    start, end = capture.get('server_batch_audio_start'), capture.get('server_batch_audio_end')
    return (
        isinstance(start, (int, float))
        and isinstance(end, (int, float))
        and not (isinstance(start, bool) or isinstance(end, bool))
        and math.isfinite(start)
        and math.isfinite(end)
        and start < end
    )


def no_live_audio_evidence(row: Mapping) -> bool:
    """A processing or completed server recording with no live or pusher audio evidence.

    This alone cannot exempt a recording from registration. The producer or the
    missing-window transaction must also fence a late first commit.
    """
    return bool(
        owned(row)
        and row.get('status') in {'processing', 'completed'}
        and not row.get('server_batch_audio_received')
        and not has_retained_audio(row)
        and RETAINED_AT not in row
        and not any(
            row.get(key)
            for key in (
                'record_upload_revision',  # Opening an upload session alone can advance it.
                'record_wal_handoff_present',
                'record_upload_failed',
                'record_upload_sessions',
                'record_audio_partial',
            )
        )
    )


def has_audio(capture: Mapping) -> bool:
    return bool(capture.get('has_content')) and has_retained_audio(capture)


def producer_drained(row: Mapping) -> bool:
    # A terminating producer attests its last writer only after storage I/O settles.
    # A new socket advances the revision. Missing tokens or a stale lease prove nothing.
    revision = row.get('listen_audio_revision')
    return bool(
        revision
        and row.get('live_archive_drained_revision') == revision
        and row.get('listen_audio_writers') == {}
        and not row.get('record_upload_sessions')
    )


def live_audio_uncommitted(capture: Mapping) -> bool:
    """A live capture holding audio whose first archive window has not committed yet.

    The listen session marks ``server_batch_audio_received`` at the first frame and writes
    ``has_content`` only when a 60-second archive window commits. Until then the audio lives in the
    session, which commits it with the next frame after the row leaves ``in_progress``, or at teardown.

    A row with a reconnect producer is excluded: its archive writes are fenced once the row leaves
    ``in_progress``, so the session could not commit the audio an early finish depends on.
    """
    return bool(
        owned(capture)
        and capture.get('server_batch_audio_received') is True
        and capture.get('server_batch_audio_closed') is not True
        and not has_audio(capture)
        and not listen_reconnect.producer(capture)
    )


# A repeated or retried finish must not cut the seconds-old successor recording.
EARLY_FINISH_MIN_AGE_SECONDS = 10.0


def user_finish_admits(uid: str, capture: Mapping, now: datetime) -> bool:
    """A user finish inside the first archive window is a real finish, not an empty recording.

    Rolls out with the fast first transcript: the same switch and the same ``v3-fast-finish`` cohort.
    """
    created = capture.get('created_at')
    if not live_audio_uncommitted(capture) or not isinstance(created, datetime) or not manual_end_marker_enabled():
        return False
    if (now - (created if created.tzinfo else created.replace(tzinfo=timezone.utc))).total_seconds() < (
        EARLY_FINISH_MIN_AGE_SECONDS
    ):
        return False
    mode = os.getenv('CONVERSATIONS_V3_FAST_FINISH', 'cohort').strip().lower()
    return mode == 'on' or (mode == 'cohort' and in_rollout_cohort(uid, 'v3-fast-finish'))


def proven_empty(capture: Mapping) -> bool:
    """A closed, received-empty server archive owes no recording obligation."""
    return (
        owned(capture)
        and capture.get('server_batch_audio_closed') is True
        and capture.get('server_batch_audio_received') is False
        and not capture.get('record_upload_failed')
        and not capture.get('record_upload_sessions')
        and not has_audio(capture)
    )


def language_compatible(capture: Mapping, language: str | None) -> bool:
    stored, requested = normalized_stt_language(capture.get('language')), normalized_stt_language(language)
    return not owned(capture) or stored == requested or (stored in AUTO_LANGUAGES and requested in AUTO_LANGUAGES)


def capture_compatible(host, capture: Mapping) -> bool:
    return not owned(capture) or bool(
        language_compatible(capture, request_language(host))
        and request_reason(host, existing_capture=True, capture=capture) is None
    )


# App builds whose first-run voice step only finishes once live words arrive (app #26852 gate,
# 1.0.603 on; fixed by app #27555 in iOS 1.0.606 and Android 1.0.607). Batch-only sends those builds
# no live words, so first-run sessions on them stay live until they update. Remove with the builds.
FIRST_RUN_LIVE_WORDS_BUILDS = {'ios': ((1, 0, 603), (1, 0, 605)), 'android': ((1, 0, 603), (1, 0, 606))}


def first_run_live_words_build(platform: str | None, app_version: str | None) -> bool:
    bounds = FIRST_RUN_LIVE_WORDS_BUILDS.get((platform or '').strip().lower())
    match = re.match(r'^\s*(\d+)\.(\d+)\.(\d+)', app_version or '')
    if bounds is None or match is None:
        return False
    version = tuple(int(part) for part in match.groups())
    return bounds[0] <= version <= bounds[1]


def server_text_refused(uid: str) -> bool:
    from utils.stt import server_text

    return server_text.refused(uid)


def suppress_live(host) -> bool:
    from utils.metrics import OMI_LISTEN_SERVER_BATCH_SUPPRESSION_TOTAL
    from utils.observability.reasons import ReasonFamily, ServerBatchSuppressionReason, reason_label
    from utils.observability.transcription import bounded_client_platform

    capture = getattr(host, 'batch_record_capture', None) or {}
    reason = request_reason(host, existing_capture=owned(capture), capture=capture)
    if not owned(capture) and not enabled():
        reason = 'not_enabled'
    if reason is None and not language_compatible(capture, request_language(host)):
        reason = 'profile_mismatch'
    if reason is None and not owned(capture):
        reason = 'capture_not_owned' if enabled() else 'not_enabled'
    suppressed = reason is None
    try:
        OMI_LISTEN_SERVER_BATCH_SUPPRESSION_TOTAL.labels(
            decision='suppressed' if suppressed else 'live',
            language=bounded_language(request_language(host)),
            reason=reason_label(ReasonFamily.LIVE_STT, reason or 'suppressed', ServerBatchSuppressionReason),
            client_platform=bounded_client_platform(
                getattr(getattr(host, 'client_device_context', None), 'platform', None)
            ),
        ).inc()
    except Exception:
        pass  # Telemetry cannot interrupt provider admission.
    return suppressed


def request_eligible(host, *, existing_capture: bool = False) -> bool:
    return request_reason(host, existing_capture=existing_capture) is None


def request_reason(host, *, existing_capture: bool = False, capture: Mapping | None = None) -> str | None:
    """A learned profile selects the cohort, never the recognizer language proof."""
    # Cap-paused bootstrap has no request yet and cannot own batch custody.
    if getattr(host, 'request', None) is None:
        return 'not_enabled'
    if server_text_refused(host.request.uid):
        return 'not_enabled'  # Its live sound goes to the held store, never to the queue.
    language = request_language(host)
    profile = getattr(host, 'language_profile', None)
    primary = getattr(profile, 'primary', None)
    expected = getattr(profile, 'expected', ())
    platform = getattr(getattr(host, 'client_device_context', None), 'platform', None)
    if not enabled() and not existing_capture:
        return 'not_enabled'
    if getattr(host, 'server_batch_initialized', False) and not getattr(host, 'server_batch_only', False):
        return 'not_enabled'
    if not getattr(host, 'private_cloud_sync_enabled', False):
        return 'private_sync_off'
    if host.use_custom_stt or getattr(host, 'server_batch_byok', False):
        return 'custom_stt'
    if host.is_multi_channel:
        return 'multi_channel'
    if host.request.source == 'phone_call':
        return 'phone_call'
    if host.request.onboarding_mode:
        return 'onboarding'
    if not existing_capture and getattr(host, 'first_run_live_words', False) is True:
        return 'first_run_voice'
    if (
        not audio_outbox_enabled()
        or not getattr(host, 'pusher_enabled', False)
        or not os.getenv('HOSTED_PUSHER_API_URL')
    ):
        return 'pusher_unavailable'
    # A preview promotion is its own durable admission, independent of the
    # learned-profile/cohort gates for newly selected server-batch sessions.
    if owned(capture or {}) and (capture or {}).get(PREVIEW_CUSTODY_MARKER):
        return None
    if owned(capture or {}) and ((capture or {}).get('external_data') or {}).get(PREVIEW_CUSTODY_MARKER):
        return None
    # This grants only lookup permission. Once loaded, capture_compatible checks
    # the durable marker and language rather than admitting an unowned row.
    if existing_capture and capture is None and getattr(host.request, 'local_preview', False):
        return None
    # Lookup callers do not have the stored capture yet. Allow them to find a
    # prior durable owner across rollback; suppress_live separately requires it.
    if not existing_capture and not selected(host.request.uid, platform, host.request.source):
        return 'platform_unselected'
    resolved = normalized_stt_language(host.language)
    if (
        not undeclared(host)
        and language != resolved
        and not (language in AUTO_LANGUAGES and resolved in AUTO_LANGUAGES)
    ):
        return 'profile_mismatch'
    auto = language in AUTO_LANGUAGES
    if auto:
        if not (existing_capture or auto_selected(host.request.uid, platform)):
            return 'language_auto'
        if getattr(profile, 'source', None) != 'learned':
            return 'profile_mismatch'
    elif language not in SUPPORTED and language not in unsupported_languages():
        return 'language_unsupported'
    # Only the newly admitted declared-language path may have unsupported
    # expected codes. Supported declarations and auto retain their old gates.
    profile_languages = SUPPORTED
    profile_primary = primary
    declared_primary = language
    if language in UNSUPPORTED:
        allowed = unsupported_languages()
        profile_languages = SUPPORTED | allowed | {canonical_language(code) for code in allowed}
        profile_primary = canonical_language(primary)
        declared_primary = canonical_language(language)
    if (
        (not auto and profile_primary not in profile_languages)
        or (not auto and profile_primary != declared_primary)
        or not expected
        or not all(normalized_stt_language(code) in profile_languages for code in expected)
    ):
        return 'profile_mismatch'
    return None


def generation_request(host, previous_id: str | None) -> tuple[str, dict[str, bool]]:
    """Only the active recording can pass its preview admission to a new generation."""
    prior = getattr(host, 'batch_record_capture', None) or {}
    continuing = bool(getattr(host, 'server_batch_only', False) and owned(prior))
    # Never use the marker-free local-preview lookup permission to request a write.
    preview = bool(
        continuing
        and previous_id
        and prior.get('id') == previous_id
        and prior.get(PREVIEW_CUSTODY_MARKER) is True
        and prior.get('private_cloud_sync_enabled')
        and language_compatible(prior, request_language(host))
    )
    if request_reason(host, existing_capture=continuing, capture=prior if preview else {}) is not None:
        return host.language, {}
    options = {'server_batch_requested': True, 'server_batch_continuation': continuing}
    if preview:
        options['preview_continuation'] = True
        return prior['language'], options
    return capture_language(host), options
