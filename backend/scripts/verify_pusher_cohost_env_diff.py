#!/usr/bin/env python3
"""Fail closed when pusher and backend-listen charts diverge without explanation.

Decision 4 of pusher-production-hardening: a shared-config / shared-code-path
host must be verified against its co-hosts, not against its own history. The
2026-08-30 finalization outage shipped ``process_conversation`` onto pusher
while ``MEMORY_ENABLED`` (and the conversation-notes rollout flags) existed
only on backend-listen.

This gate compares explicit ``env:`` key names in the Helm values files — the
keys that actually ship. Shared ``envFrom`` ConfigMap names must also match.
It never reads ConfigMap or Secret values.

Unexplained listen-only or pusher-only keys fail. The current residuals are
an explicit allowlist so a *new* flag cannot repeat the outage class. Growing
the allowlist is a reviewed decision; shrinking it is required when a key
lands on both hosts. Required-identical literals (the shared finalizer
rollout flags) must exist on both hosts with the same value.

Stdlib-only. Runs in pre-push/CI and in the pusher deploy workflows::

  python3 backend/scripts/verify_pusher_cohost_env_diff.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENVIRONMENTS = ("dev", "prod")

REQUIRED_IDENTICAL_LITERALS = (
    "PUSHER_RECORD_CLOSE_NOTIFY_ENABLED",
    "PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED",
    # Summary default context runs on both cohosts. A missing binding refuses the roll.
    "EPISODE_COMPOSER_DEFAULT_CONTEXT_ENABLED",
    "HOME_SETTLED_EMPTY_WIRE_ENABLED",
    "CONVERSATION_NOTES_SCALED_DETAIL_ENABLED",
    "MEMORY_ENABLED",
    "MEETING_NOTES_EVIDENCE_WAIT_SECONDS",
    "CLIENT_SUMMARIES_AT_CAP_ENABLED",
    # Both process_conversation hosts must read the same managed-spend ledger
    # switch; a listen-only value would leave pusher-hosted direct-provider
    # spend invisible to llm_gateway_attempts (free-tier program, Move 1).
    "LLM_GATEWAY_ACCOUNTING_ENABLED",
)

# Explained listen-only residuals. New listen-only keys fail until added here
# *or* declared on pusher. Do not copy secret refs onto pusher from this list
# without an ExternalSecret inventory (#12298).
_TRANSLATION_LISTEN_ONLY = frozenset(
    {
        # Visibility belongs to authenticated listen sockets and opt-in detail
        # reads; pusher hosts neither transport and must not admit this spend.
        'TRANSLATION_DEMAND_GATE_ENABLED',
        'TRANSLATION_ONOPEN_ENABLED',
        'TRANSLATION_ONDEMAND_MAX_SEGMENTS',
        'TRANSLATION_ONDEMAND_MAX_CHARS',
        'TRANSLATION_ONDEMAND_DEADLINE_SECONDS',
        'TRANSLATION_ONDEMAND_MAX_OUTPUT_TOKENS',
        'TRANSLATION_ONDEMAND_UID_DAILY_CHARS',
        'TRANSLATION_ONDEMAND_GLOBAL_DAILY_CHARS',
        'TRANSLATION_ONDEMAND_MAX_CATCHUP_PAGES',
        # Translation cache TTLs belong to backend-listen and Cloud Run API
        # callers; pusher has no TranslationService/cache callsite.
        'TRANSLATION_CACHE_TTL',
        'TRANSLATION_NEGATIVE_CACHE_TTL',
    }
)
# The API domain and the Review routes run on backend-listen. Pusher's
# pusher/main.py entrypoint does not mount routers/review.py.
_REVIEW_SURFACE_LISTEN_ONLY = frozenset({'REVIEW_SURFACE_MODE'})
# Listen owns provider handovers, client_state presence and background pauses.
# Pusher receives audio and transcripts from the adopted lane.
_DEMAND_LISTEN_ONLY = frozenset(
    {
        'STT_LIVE_DEMAND_ENABLED',
        'STT_LIVE_DEMAND_PERCENT',
        'STT_LIVE_DEMAND_UID_ALLOWLIST',
        'STT_LIVE_DEMAND_MIN_DWELL_SECONDS',
        'LISTEN_CLOSE_VENDOR_STT_ON_BACKGROUND_PERCENT',
    }
)
# Only the listen receive loop promotes unexpected local-preview audio.
_PREVIEW_CUSTODY_LISTEN_ONLY = frozenset({'LISTEN_PREVIEW_BATCH_CUSTODY_ENABLED'})
# Only listen WebSocket reconnects run the stale-page scanner. Pusher consumes
# admitted jobs; this kill switch must not disable their finalization/retries.
_RECONNECT_RECOVERY_LISTEN_ONLY = frozenset({'STALE_IN_PROGRESS_RECOVERY_ENABLED'})
# main.py owns the singleton replay pass. Pusher consumes finalizations but
# never schedules that pass; copying this binding there would imply ownership
# it does not have. Live admission's dispatch mode remains unchanged.
_FINALIZATION_REPLAY_LISTEN_ONLY = frozenset(
    {
        'LISTEN_FINALIZATION_REPLAY_ENABLED',
        'LISTEN_FINALIZATION_TASKS_QUEUE',
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL',
        'LISTEN_FINALIZATION_TASKS_INVOKER_SA',
        'LISTEN_FINALIZATION_TASKS_MAX_ATTEMPTS',
    }
)
# main.py owns sync intake, recovery RPC and serving startup. pusher.main mounts
# none of those surfaces and never starts the dedicated GPU process.
_BATCH_PIPELINE_LISTEN_ONLY = frozenset(
    {
        # Account protection, consent and erasure writers are mounted by the
        # API. Pusher finalizes conversations without mutating account policy.
        'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED',
        # Held expiry/requeue is owned by main.py maintenance/RPC and GPU workers;
        # pusher does not run the held maintenance loop or worker failure writer.
        'BATCH_HELD_DEAD_LETTER_ENABLED',
        # The hourly census runs on the same main.py held maintenance lane.
        'BATCH_PARKED_JOB_SWEEPER_ENABLED',
        # main.py owns the record intake drain; pusher.main never starts it.
        'RECORD_SEAL_REPAIR_FRESH_ENABLED',
        # Only main.py admits native record units; pusher never assigns GPU queue priority.
        'RECORD_INTAKE_AGE_PRIORITY_ENABLED',
        # The serving controller and worker scheduler own these switches. Pusher runs neither.
        'BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED',
        'BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED',
        'BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED',
        'BATCH_INPUT_EXPIRING_ENABLED',
        'RECORD_FRESH_MERGE_ENABLED',
        'RECORD_NOTES_EAGER_ENABLED',
        'RECORD_FOLLOWUP_WAKE_ENABLED',
        'RECORD_SEAL_WAKE_PRESERVED_ENABLED',
        'BATCH_CONTROL_CANDIDATE_FANOUT',
        'BATCH_ADMISSION_PARALLEL_CALLS',
        'BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS',
        # Packing telemetry belongs to sync intake and pull. Pusher owns neither.
        'BATCH_PIPELINE_PACKING_SAMPLE_RATE',
        # Listen admits/suppresses managed live STT; pusher only retains audio.
        'SERVER_BATCH_UNSUPPORTED_LANGUAGES',
        'BATCH_PIPELINE_ENABLED',
        'BATCH_PIPELINE_UID_ALLOWLIST',
        'BATCH_PIPELINE_SERVING_ENABLED',
        'BATCH_PIPELINE_API_URL',
        'BATCH_PIPELINE_WORKER_ENABLED',
        'BATCH_PIPELINE_WORKER_AUDIENCE',
        'BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT',
        'BATCH_PIPELINE_UNIT_SECONDS',
        'BATCH_PIPELINE_AUTHORITATIVE_LABELS_ENABLED',
        'BATCH_PIPELINE_REQUIRE_LIVE_TARGET_ENABLED',
        'BATCH_PIPELINE_RECOVERY_ALL_ADMITTED',
        'BATCH_PIPELINE_CORRECTNESS_METRICS_ENABLED',
        'BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED',
        # Only main.py's batch worker RPC and serving loop schedule merge heads
        # and projection follow-ups; pusher mounts neither surface.
        'BATCH_PIPELINE_HEAD_PRIORITY_ENABLED',
        'BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED',
        'BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED',
        'BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED',
        'BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED',
        'BATCH_PIPELINE_TERMINAL_EMPTY_DISPOSITION_ENABLED',
        'BATCH_PIPELINE_RECOVERY_MODE',
        'BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST',
        'BUCKET_BATCH_PIPELINE',
    }
)
_RECORD_LATENCY_LISTEN_ONLY = frozenset(
    {
        'RECORD_FRESH_MERGE_ENABLED',
        'RECORD_NOTES_EAGER_ENABLED',
        'RECORD_FOLLOWUP_WAKE_ENABLED',
        'RECORD_SEAL_WAKE_PRESERVED_ENABLED',
    }
)
# Only the listen lifecycle loop rotates live v3 recordings; pusher never owns a capture socket.
_V3_ROTATION_LISTEN_ONLY = frozenset(
    {
        'CONVERSATIONS_V3_RECORDING_ROTATION',
        'CONVERSATIONS_V3_ROTATION_MIN_SECONDS',
        'CONVERSATIONS_V3_ROTATION_MAX_SECONDS',
    }
)
LISTEN_ONLY_ALLOWED: dict[str, frozenset[str]] = {
    "dev": frozenset(
        {
            # Listen mounts sync upload admission; pusher never accepts sync filenames.
            "SYNC_FUTURE_CAPTURE_CLAMP_ENABLED",
            # SCA-3881: only backend-listen builds the 860-child STT zero baseline;
            # pusher drops ~30k zero omi_fallback_total series.
            "OMI_FALLBACK_STT_ZERO_BASELINE",
            # The unlimited_v2 backfill/import day cap is enforced by listen
            # admission and the Cloud Run sync/batch hosts through the shared
            # funded allowance; pusher never admits managed transcription
            # against a user-day.
            "UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED",
            "UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS",
            # Managed listen-only STT rollout; pusher is not a live audio receiver.
            "PARAKEET_BATCH_PRESSURE_MIN_REPLICAS",
            "PARAKEET_BATCH_PRESSURE_POOL_HOST",
            "PARAKEET_WINDOW_ALLOCATION_PERCENT",
            # Pusher never creates a window decoder or owns its delivery deadline.
            "PARAKEET_WINDOW_DEADLINE_CUT_POST_LATENCY_SECONDS",
            "PARAKEET_WINDOW_MAX_SESSIONS",
            "PARAKEET_WINDOW_MAX_CONTEXT_SECONDS",
            "PARAKEET_WINDOW_PACE_SECONDS",
            "PARAKEET_WINDOW_POST_TIMEOUT_SECONDS",
            "SONIOX_CIRCUIT_COOLDOWN_SECONDS",
            "SONIOX_CIRCUIT_FAILURE_THRESHOLD",
            "STT_ACCOUNT_CIRCUIT_COOLDOWN_SECONDS",
            "STT_CIRCUIT_HALF_OPEN_PROBES",
            "STT_SHED_CONNECT_FAILURES",
            "STT_FAILOVER_RECOVERY_ENABLED",
            "STT_LEARNED_LANGUAGE_PROFILE",
            "STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT",
            # Fleet live routing and runway polling run on backend-listen only.
            "STT_NO_TEXT_SECONDS",
            "STT_ROUTING_MODE",
            "STT_ROUTING_ON_PERCENT",
            "STT_ROUTING_TARGETS_JSON",
            "STT_ROUTING_DISRUPTION_GATE",
            "STT_ROUTING_REDIS_TIMEOUT_SECONDS",
            # Sync HTTP intake is mounted by main.py; pusher mounts no sync router.
            "SYNC_FINALIZE_TARGET_RECOVERY_ENABLED",
            "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED",
            "ACCOUNT_CUTOVER_ENFORCEMENT",
            "DESKTOP_UPDATE_POINTERS_MODE",
            "DESKTOP_UPDATE_RECONCILE_SAMPLE_RATE",
            # Legacy mobile HTTP TTS rollback; pusher mounts no TTS router.
            "ELEVENLABS_API_KEY",
            "FAIR_USE_3DAY_SPEECH_MS",
            "FAIR_USE_BUCKET_SECONDS",
            "FAIR_USE_CHECK_INTERVAL_SECONDS",
            "FAIR_USE_CLASSIFIER_ABUSE_SCORE_THRESHOLD",
            "FAIR_USE_CLASSIFIER_COOLDOWN_SECONDS",
            "FAIR_USE_CLASSIFIER_LOOKBACK_DAYS",
            "FAIR_USE_CLASSIFIER_MODEL",
            "FAIR_USE_DAILY_SPEECH_MS",
            "FAIR_USE_ENABLED",
            "FAIR_USE_EXEMPT_UIDS",
            "FAIR_USE_KILL_SWITCH",
            "FAIR_USE_REDIS_RETENTION_SECONDS",
            "FAIR_USE_RESTRICT_DAILY_DG_MS",
            "FAIR_USE_WEEKLY_SPEECH_MS",
            "GCP_LOCATION",
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "HOSTED_PUSHER_API_URL",
            "HOSTED_TRANSLATION_API_URL",
            "HOSTED_VAD_API_URL",
            "LISTEN_FINALIZATION_BYOK_ABANDONMENT_ENABLED",
            "LISTEN_FINALIZATION_ORPHAN_STALE_SECONDS",
            # Reconnect admission is local to the /v4/listen runtime; pusher does not open client listen sockets.
            "LISTEN_RECONNECT_BUDGET_PER_MIN",
            "MCP_OAUTH_CHATGPT_CLIENT_SECRET",
            "MEMORY_TYPESENSE_COLLECTION",
            "OMI_FIRESTORE_DATA_PLANE_PROJECT",
            "OMI_PARITY_PACK_ALLOWED_PRINCIPALS",
            "OMI_PARITY_PACK_CAPTURE",
            "OMI_PARITY_PACK_EXPORT_INTERVAL_SECONDS",
            "OMI_PARITY_PACK_GCS_URI",
            "OMI_PARITY_PACK_ROOT",
            "OPENROUTER_API_KEY",
            "POSTHOG_PROJECT_API_KEY",
            # Only backend-listen serves api.omiapi.com; its shared-chat route
            # validates the frontend service OIDC identity at the API edge.
            "PUBLIC_SHARED_CONVERSATION_CHAT_FRONTEND_AUDIENCE",
            "PUBLIC_SHARED_CONVERSATION_CHAT_FRONTEND_INVOKER_SA",
            "PUBLIC_SHARED_CONVERSATION_CHAT_MODE",
            "RAPID_API_KEY",
            "REFERRAL_PUBLIC_BASE_URL",
            "TRANSLATION_SERVICE_MODELS",
            # HTTP read-aloud routers mount only on backend-listen, not pusher.
            "TTS_PROVIDER",
            "TWILIO_API_KEY_SECRET",
            "TWILIO_AUTH_TOKEN",
            "USE_VERTEX_AI",
            "VAD_GATE_MODE",
            "WAKE_WORD_ADJUDICATION_ENABLED",
            "X_OAUTH_CLIENT_SECRET",
        }
    )
    | _TRANSLATION_LISTEN_ONLY
    | _REVIEW_SURFACE_LISTEN_ONLY
    | _DEMAND_LISTEN_ONLY
    | _PREVIEW_CUSTODY_LISTEN_ONLY
    | _RECONNECT_RECOVERY_LISTEN_ONLY
    | _V3_ROTATION_LISTEN_ONLY
    | _BATCH_PIPELINE_LISTEN_ONLY,
    "prod": frozenset(
        {
            # Listen admits listend peers on its WebSocket receiver.
            "LISTEN_EDGE_ENABLED",
            # SCA-3881: only backend-listen builds the 860-child STT zero baseline;
            # pusher drops ~30k zero omi_fallback_total series.
            "OMI_FALLBACK_STT_ZERO_BASELINE",
            "LISTEN_EDGE_TRUSTED_CIDRS",
            # Listen selects the pushd destination and shadow cohort at session start.
            "LISTEN_PUSHD_ROUTE_MODE",
            "LISTEN_PUSHD_MIRROR_PERCENT",
            "HOSTED_PUSHD_API_URL",
            # SCA-6184 preserves the epoch on Listen during A4. Pusher does not run the late-sweep reconciler.
            "FIRESTORE_MIGRATION_EPOCH",
            # SCA-4790: the first-week summary guarantee serves the listen server only.
            # Pusher finalizes recordings in-process, but David's 2026-12-12 producer
            # approval named listen and the main app server, so pusher stays off until
            # its own decision. Listen carries its value in chart env, which overrides
            # the shared prod-omi-backend-config envFrom (that map stays false).
            "FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED",
            "FIRST_WEEK_SUMMARY_DEADLINE_HOURS",
            # SCA-6392: Pusher leaves these unbound and defaults both behaviors
            # off at startup pending their scoped admission. Listen keeps its bindings.
            "BATCH_READY_COUNT_CAP_ENABLED",
            "DELETION_MARKER_FOUND_CACHE",
            # 2026-11-18 listen chart fold of values listen already served (privateEnv overlay /
            # lead2 f9bdc4). They equal the code defaults, so pusher, which leaves them unset, behaves the same.
            "MEDIA_NOISE_MODE",
            "MEDIA_NOISE_MODE_SERVE_PERCENT",
            # Prod holds CPU projection off; pusher never constructs Projector.
            "BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED",
            # Legacy allowance-period behavior is consumed by backend-listen's batch RPCs; pusher does not mount them.
            "BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED",
            # Listen mounts sync upload admission; pusher never accepts sync filenames.
            "SYNC_FUTURE_CAPTURE_CLAMP_ENABLED",
            # SCA-3881: only backend-listen builds the 860-child STT zero baseline;
            # pusher drops ~30k zero omi_fallback_total series.
            "OMI_FALLBACK_STT_ZERO_BASELINE",
            # The unlimited_v2 backfill/import day cap is enforced by listen
            # admission and the Cloud Run sync/batch hosts through the shared
            # funded allowance; pusher never admits managed transcription
            # against a user-day.
            "UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED",
            "UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS",
            # Only listen reads the mobile/web server-batch-only cohorts: server_batch.selected via
            # request_eligible and via eligible <- create_in_progress_conversation, both called only
            # from routers/listen. Pusher's finalizer uses owned/has_audio and never admits capture.
            "SERVER_BATCH_ONLY_MOBILE_PERCENT",
            # Same listen-only admission path for learned auto-language mobile/web captures.
            "SERVER_BATCH_ONLY_AUTO_LANGUAGE_PERCENT",
            "SERVER_BATCH_ONLY_WEB_PERCENT",
            # Managed listen-only STT rollout; pusher is not a live audio receiver.
            "PARAKEET_BATCH_PRESSURE_MIN_REPLICAS",
            "PARAKEET_BATCH_PRESSURE_POOL_HOST",
            "PARAKEET_WINDOW_ALLOCATION_PERCENT",
            # Pusher never creates a window decoder or owns its delivery deadline.
            "PARAKEET_WINDOW_DEADLINE_CUT_POST_LATENCY_SECONDS",
            "PARAKEET_WINDOW_MAX_SESSIONS",
            "PARAKEET_WINDOW_FIRST_TEXT_DEADLINE_SECONDS",
            "PARAKEET_WINDOW_MAX_EMPTY_STREAK",
            # Listen-only live-window kill switch (routerbench 2026-10-30).
            "PARAKEET_WINDOW_REPLICA_RECOVERY_ENABLED",
            "PARAKEET_WINDOW_MAX_CONTEXT_SECONDS",
            "PARAKEET_WINDOW_PACE_SECONDS",
            "PARAKEET_WINDOW_POST_TIMEOUT_SECONDS",
            # Listen-only Soniox idle-close treatment cohort; pusher opens no Soniox stream.
            "SONIOX_CIRCUIT_COOLDOWN_SECONDS",
            "SONIOX_CIRCUIT_FAILURE_THRESHOLD",
            "STT_ACCOUNT_CIRCUIT_COOLDOWN_SECONDS",
            "STT_CIRCUIT_HALF_OPEN_PROBES",
            "STT_SHED_CONNECT_FAILURES",
            "STT_FAILOVER_RECOVERY_ENABLED",
            "STT_NO_TEXT_RESCUE_ENABLED",
            "STT_LEARNED_LANGUAGE_PROFILE",
            "STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT",
            # Staged sync-lineage rollout: the live revision fence runs in listen
            # transcript writes; pusher reaches no sync intake or live-write site.
            "SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST",
            # Fleet live routing and runway polling run on backend-listen only.
            "STT_NO_TEXT_SECONDS",
            "STT_ROUTING_MODE",
            "STT_ROUTING_ON_PERCENT",
            "STT_ROUTING_TARGETS_JSON",
            "STT_ROUTING_DISRUPTION_GATE",
            "STT_ROUTING_REDIS_TIMEOUT_SECONDS",
            # Sync HTTP intake is mounted by main.py; pusher mounts no sync router.
            "SYNC_FINALIZE_TARGET_RECOVERY_ENABLED",
            "SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED",
            "ACCOUNT_CUTOVER_ENFORCEMENT",
            "ACCOUNT_DELETION_DISPATCH_MODE",
            "ACCOUNT_DELETION_TASKS_QUEUE",
            # Conversation purge/erasure dispatch runs in main.py's reconciler; pusher never enqueues it.
            "BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS",
            "CONVERSATION_ERASURE_TASKS_QUEUE",
            "BETA_PROMOTION_TOKEN",
            "DESKTOP_UPDATE_POINTERS_MODE",
            "DESKTOP_UPDATE_RECONCILE_SAMPLE_RATE",
            # Legacy mobile HTTP TTS rollback; pusher mounts no TTS router.
            "ELEVENLABS_API_KEY",
            "FAIR_USE_3DAY_SPEECH_MS",
            "FAIR_USE_BUCKET_SECONDS",
            "FAIR_USE_CHECK_INTERVAL_SECONDS",
            "FAIR_USE_CLASSIFIER_ABUSE_SCORE_THRESHOLD",
            "FAIR_USE_CLASSIFIER_COOLDOWN_SECONDS",
            "FAIR_USE_CLASSIFIER_LOOKBACK_DAYS",
            "FAIR_USE_CLASSIFIER_MODEL",
            "FAIR_USE_DAILY_SPEECH_MS",
            "FAIR_USE_ENABLED",
            "FAIR_USE_EXEMPT_UIDS",
            "FAIR_USE_KILL_SWITCH",
            "FAIR_USE_REDIS_RETENTION_SECONDS",
            "FAIR_USE_RESTRICT_DAILY_DG_MS",
            "FAIR_USE_WEEKLY_SPEECH_MS",
            "GCP_LOCATION",
            "GEMINI_API_KEY",
            "HOSTED_PUSHER_API_URL",
            "HOSTED_VAD_API_URL",
            "LISTEN_FINALIZATION_BYOK_ABANDONMENT_ENABLED",
            "LISTEN_FINALIZATION_ORPHAN_STALE_SECONDS",
            # Reconnect admission is local to the /v4/listen runtime; pusher does not open client listen sockets.
            "LISTEN_RECONNECT_BUDGET_PER_MIN",
            # The mobile batch reconnect protocol is local to the /v4/listen runtime and the
            # backend-sync quiet-check reconciler; pusher never opens client listen sockets.
            "LISTEN_BATCH_RECONNECT_ENABLED",
            "MCP_OAUTH_CHATGPT_CLIENT_SECRET",
            "MCP_OAUTH_CLIENTS_JSON",
            "MEMORY_TYPESENSE_COLLECTION",
            "MEMORY_V3_CURSOR_SECRET",
            "OMI_FIRESTORE_DATA_PLANE_PROJECT",
            # Only backend-listen serves api.omi.me; its shared-chat route
            # validates the frontend service OIDC identity at the API edge.
            "PUBLIC_SHARED_CONVERSATION_CHAT_FRONTEND_AUDIENCE",
            "PUBLIC_SHARED_CONVERSATION_CHAT_FRONTEND_INVOKER_SA",
            "PUBLIC_SHARED_CONVERSATION_CHAT_MODE",
            "REFERRAL_PUBLIC_BASE_URL",
            "TRANSLATION_SERVICE_MODELS",
            # HTTP read-aloud routers mount only on backend-listen, not pusher.
            "TTS_PROVIDER",
            "TWILIO_API_KEY_SECRET",
            "TWILIO_AUTH_TOKEN",
            "USE_VERTEX_AI",
            "VAD_GATE_MODE",
            "WAKE_WORD_ADJUDICATION_ENABLED",
            "X_OAUTH_CLIENT_SECRET",
        }
    )
    | _TRANSLATION_LISTEN_ONLY
    | _REVIEW_SURFACE_LISTEN_ONLY
    | _DEMAND_LISTEN_ONLY
    | _PREVIEW_CUSTODY_LISTEN_ONLY
    | _RECONNECT_RECOVERY_LISTEN_ONLY
    | _V3_ROTATION_LISTEN_ONLY
    | (_BATCH_PIPELINE_LISTEN_ONLY - {'BATCH_PIPELINE_UID_ALLOWLIST'})
    | _FINALIZATION_REPLAY_LISTEN_ONLY,
}

# Pusher owns the process-local shadow worker; sync/backfill also runs the
# authoritative final pass from stage B. Backend-listen must stay excluded. Validate
# exact literals below as well as names, rather than exempting arbitrary values.
PROD_FINAL_PASS_SHADOW_VALUES = {
    "HOSTED_DIARIZATION_API_URL": ("http://172.16.160.20/diarizer-batch", None),
    "TRANSCRIPTION_FINAL_PASS_DIARIZER": ("pyannote_shadow", None),
    "TRANSCRIPTION_FINAL_PASS_BACKEND": ("pyannote", None),
    "TRANSCRIPTION_FINAL_PASS_UID_ALLOWLIST": ("vi7SA9ckQCe4ccobWNxlbdcNdC23", None),
    "TRANSCRIPTION_FINAL_PASS_PERCENT": ("0", None),
    "TRANSCRIPTION_FINAL_PASS_AUTHORITATIVE": ("true", None),
    "TRANSCRIPTION_FINAL_PASS_SYNC_ENABLED": ("true", None),
    "TRANSCRIPTION_SYNC_FINAL_PASS_HOURLY_AUDIO_HOURS": ("10", None),
    "TRANSCRIPTION_SYNC_FINAL_PASS_HOURLY_REQUESTS": ("1000", None),
}

PUSHER_ONLY_ALLOWED: dict[str, frozenset[str]] = {
    "dev": frozenset(
        {
            "GOOGLE_CLIENT_ID",
            "REDIS_DB_HOST",
            "TYPESENSE_HOST",
            "PUSHER_STORAGE_PCM_BUDGET_MB",
            # Only pusher owns the drained recording worker's producer-pending retry bound.
            "PUSHER_RECORD_SEAL_PENDING_RETRY_BOUND_ENABLED",
            "PUSHER_RECORD_SEAL_WAKE_ENABLED",
        }
    ),
    # Pusher retains its cloud/BYOK credential; listen has no managed cloud key.
    "prod": frozenset(
        {
            # Only pusher owns the drained recording worker's producer-pending retry bound.
            "PUSHER_RECORD_SEAL_PENDING_RETRY_BOUND_ENABLED",
            "PUSHER_RECORD_SEAL_WAKE_ENABLED",
            # Only pusher owns closed recording workers and their eviction proof.
            "PUSHER_MAX_CLOSED_RECORD_DRAINS",
            "PUSHER_ABANDON_EVICTED_TOKENS",
            "PUSHER_MAX_ABANDON_RECORD_DRAINS",
            "PUSHER_STORAGE_PCM_BUDGET_MB",
            # Late identity retries are scheduled only by prod pusher audio drain.
            "OWNER_IDENTITY_RETRY_COALESCE_ENABLED",
            # Custody PCM compression stays off on pusher (1 vCPU) until requalified; listen keeps
            # the code default on. 2026-11-15 pusher codec latency budget; folded back from a live edit.
            "AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED",
            # Pusher alone writes PCM chunk batches (upload_audio_chunks_batch).
            "AUDIO_ARCHIVE_REGIONAL_CHUNKS_PERCENT",
            "REDIS_DB_HOST",
            "TYPESENSE_HOST",
            # Process-local final-pass shadow is admitted only on the prod pusher.
            "TRANSCRIPTION_SHADOW_ENABLED",
            "TRANSCRIPTION_SHADOW_KILL_SWITCH",
            "TRANSCRIPTION_SHADOW_UID_ALLOWLIST",
            "TRANSCRIPTION_SHADOW_PERCENT",
            "TRANSCRIPTION_SHADOW_DAILY_AUDIO_HOURS",
            # Listen reads its STT cap enforcement and fallback cohort from privateSecretEnv (Secret
            # Manager references, not env literals); pusher keeps its public observe-only values.
            "STT_CAP_DISPATCH_ENFORCEMENT",
            "STT_CAP_DISPATCH_COHORT",
            # Retired speaker-grouping shadow (#26828): Listen dropped the empty selector (SCA-5315);
            # pusher still binds it empty until its own values are cleaned up.
            "SPEAKER_GROUPING_SHADOW_UID_ALLOWLIST",
        }
    )
    | frozenset(PROD_FINAL_PASS_SHADOW_VALUES),
}

# Queue-age publishing is active only on backend-listen. Pusher may omit the
# setting or carry the explicit disabled value used by the shared runtime env.
LISTEN_ONLY_ZERO_OR_ABSENT = frozenset({"FSR_QUEUE_AGE_PUBLISHER"})

# Shared keys whose *literal* values are allowed to differ. Name-only diffs
# belong in the only-allowed sets above, not here.
SHARED_VALUE_DIFF_ALLOWED: dict[str, frozenset[str]] = {
    # Live TDT is a listen-only experiment; pusher retains its existing STT route.
    # Final-pass shadow runs on the dev pusher finalizer only. Backend-listen
    # dispatches finalization but cannot own this process-local shadow worker.
    "dev": frozenset(
        {
            "DD_SERVICE",
            "STRIPE_ARCHITECT_MONTHLY_PRICE_ID",
            "STT_SERVICE_MODELS",
            "TRANSCRIPTION_SHADOW_ENABLED",
            "TRANSCRIPTION_SHADOW_UID_ALLOWLIST",
            "TRANSCRIPTION_SHADOW_DAILY_AUDIO_HOURS",
            # Backend-listen publishes queue age; pusher stays explicitly disabled.
            "FSR_QUEUE_AGE_PUBLISHER",
        }
    ),
    # The 1% windowed-TDT canary is listen-only. Pusher retains its streaming
    # and prerecorded policy while allocated listen sessions may lead with TDT.
    # Backend-listen also owns the queue-age publisher; pusher remains disabled.
    # SCA-6559: listen holds raw-live 1% and cache 5% after its custody spike at
    # 25%/100%; pusher keeps 25%/100%. Remove both once listen re-ramps.
    "prod": frozenset(
        {
            "BUCKET_SPEECH_PROFILES",
            "DD_SERVICE",
            "STT_SERVICE_MODELS",
            "FSR_QUEUE_AGE_PUBLISHER",
            "AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT",
            "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT",
        }
    ),
}

DEV_SHADOW_VALUES = {
    "TRANSCRIPTION_SHADOW_ENABLED": ("true", "false"),
    "TRANSCRIPTION_SHADOW_KILL_SWITCH": ("false", "false"),
    "TRANSCRIPTION_SHADOW_UID_ALLOWLIST": ("omi-release-probe", ""),
    "TRANSCRIPTION_SHADOW_PERCENT": ("0", "0"),
    "TRANSCRIPTION_SHADOW_DAILY_AUDIO_HOURS": ("1", "0"),
}

PROD_SHADOW_VALUES = {
    "TRANSCRIPTION_SHADOW_ENABLED": ("true", None),
    "TRANSCRIPTION_SHADOW_KILL_SWITCH": ("false", None),
    "TRANSCRIPTION_SHADOW_UID_ALLOWLIST": ("vi7SA9ckQCe4ccobWNxlbdcNdC23", None),
    "TRANSCRIPTION_SHADOW_PERCENT": ("0", None),
    "TRANSCRIPTION_SHADOW_DAILY_AUDIO_HOURS": ("1", None),
}


class DiffError(ValueError):
    """Raised when chart inputs cannot be parsed for a co-host comparison."""


@dataclass(frozen=True)
class EnvEntry:
    name: str
    value: str | None
    secret_key: str | None
    config_map_key: str | None


def _values_path(root: Path, service: str, env: str) -> Path:
    if service == "pusher":
        return root / "backend" / "charts" / "pusher" / f"{env}_omi_pusher_values.yaml"
    if service == "listen":
        return root / "backend" / "charts" / "backend-listen" / f"{env}_omi_backend_listen_values.yaml"
    raise DiffError(f"unknown service {service!r}")


def _env_block_lines(text: str) -> list[str]:
    lines = text.splitlines()
    started = False
    block: list[str] = []
    for line in lines:
        if not started:
            if re.match(r"^env:\s*$", line):
                started = True
            continue
        if line and not line[0].isspace() and not line.startswith("#"):
            break
        block.append(line)
    if not started:
        raise DiffError("values file has no top-level env: list")
    return block


def parse_env_entries(text: str) -> dict[str, EnvEntry]:
    """Parse explicit ``env:`` entries from a chart values file (stdlib)."""

    entries: dict[str, EnvEntry] = {}
    current: str | None = None
    body: list[str] = []

    def flush() -> None:
        nonlocal current, body
        if current is None:
            return
        blob = "\n".join(body)
        value_match = re.search(r"^\s+value:\s*(.*)$", blob, re.MULTILINE)
        value = value_match.group(1).strip().strip("\"'") if value_match else None
        secret_match = re.search(
            r"secretKeyRef:\s*\n\s*name:\s*(\S+)\s*\n\s*key:\s*(\S+)",
            blob,
        )
        config_match = re.search(
            r"configMapKeyRef:\s*\n\s*name:\s*(\S+)\s*\n\s*key:\s*(\S+)",
            blob,
        )
        entries[current] = EnvEntry(
            name=current,
            value=value,
            secret_key=secret_match.group(2) if secret_match else None,
            config_map_key=config_match.group(2) if config_match else None,
        )
        current = None
        body = []

    for line in _env_block_lines(text):
        match = re.match(r"^  - name:\s+(\S+)\s*$", line)
        if match:
            flush()
            current = match.group(1)
            body = []
            continue
        if current is not None:
            body.append(line)
    flush()
    if not entries:
        raise DiffError("values file env: list declared no names")
    return entries


def parse_envfrom_configmaps(text: str) -> set[str]:
    return set(re.findall(r"configMapRef:\s*\n\s*name:\s*(\S+)", text))


def _read_values(root: Path, service: str, env: str) -> tuple[dict[str, EnvEntry], set[str]]:
    path = _values_path(root, service, env)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DiffError(f"could not read {path}: {exc}") from exc
    return parse_env_entries(text), parse_envfrom_configmaps(text)


def validate_preflight(root: Path = ROOT) -> list[str]:
    """Return every unexplained pusher ↔ backend-listen env divergence."""

    errors: list[str] = []
    for env in ENVIRONMENTS:
        try:
            pusher_env, pusher_from = _read_values(root, "pusher", env)
            listen_env, listen_from = _read_values(root, "listen", env)
        except DiffError as exc:
            errors.append(f"[{env}] {exc}")
            continue

        if pusher_from != listen_from:
            errors.append(
                f"[{env}] envFrom ConfigMap set differs: pusher={sorted(pusher_from)} "
                f"listen={sorted(listen_from)} — co-hosts must share the same bulk source"
            )

        for flag in sorted(_RECORD_LATENCY_LISTEN_ONLY):
            if flag not in listen_env:
                errors.append(f"[{env}] record latency flag {flag} missing on backend-listen")

        publisher = "FSR_QUEUE_AGE_PUBLISHER"
        pusher_publisher = pusher_env.get(publisher)
        listen_publisher = listen_env.get(publisher)
        if listen_publisher is None or listen_publisher.value != "1":
            errors.append(f"[{env}] {publisher} must be '1' on backend-listen")
        if pusher_publisher is not None and pusher_publisher.value != "0":
            errors.append(f"[{env}] {publisher} must be '0' or absent on pusher")

        for flag in REQUIRED_IDENTICAL_LITERALS:
            pusher_entry = pusher_env.get(flag)
            listen_entry = listen_env.get(flag)
            if pusher_entry is None or listen_entry is None:
                missing = "pusher" if pusher_entry is None else "backend-listen"
                errors.append(
                    f"[{env}] required identical flag {flag} is missing on {missing} "
                    "(shared process_conversation host)"
                )
                continue
            if pusher_entry.value is None or listen_entry.value is None:
                errors.append(f"[{env}] required identical flag {flag} must be a literal on both hosts")
                continue
            if pusher_entry.value != listen_entry.value:
                errors.append(
                    f"[{env}] required identical flag {flag} disagrees: "
                    f"pusher={pusher_entry.value!r} listen={listen_entry.value!r}"
                )

        listen_only = set(listen_env) - set(pusher_env)
        pusher_only = set(pusher_env) - set(listen_env)
        allowed_listen = LISTEN_ONLY_ALLOWED[env]
        allowed_pusher = PUSHER_ONLY_ALLOWED[env]
        unexplained_listen = sorted(listen_only - allowed_listen - LISTEN_ONLY_ZERO_OR_ABSENT)
        unexplained_pusher = sorted(pusher_only - allowed_pusher)
        stale_listen = sorted(allowed_listen - listen_only)
        stale_pusher = sorted(allowed_pusher - pusher_only)

        for name in unexplained_listen:
            errors.append(
                f"[{env}] unexplained listen-only env {name} — add it to pusher "
                "or to LISTEN_ONLY_ALLOWED with a reason"
            )
        for name in unexplained_pusher:
            errors.append(
                f"[{env}] unexplained pusher-only env {name} — add it to backend-listen "
                "or to PUSHER_ONLY_ALLOWED with a reason"
            )
        for name in stale_listen:
            errors.append(f"[{env}] LISTEN_ONLY_ALLOWED entry {name} is no longer listen-only; remove it")
        for name in stale_pusher:
            errors.append(f"[{env}] PUSHER_ONLY_ALLOWED entry {name} is no longer pusher-only; remove it")

        allowed_value_diff = SHARED_VALUE_DIFF_ALLOWED[env]
        shared = set(pusher_env) & set(listen_env)
        # Accept only a complete reviewed stage, never independently widened flags.
        prod_scope = {**PROD_SHADOW_VALUES, **PROD_FINAL_PASS_SHADOW_VALUES}
        if env == "prod":
            stages = json.loads((root / "config/diarization-cohort-stages.json").read_text())
            selected = next(
                (
                    values
                    for values in stages.values()
                    if all(name in pusher_env and pusher_env[name].value == value for name, value in values.items())
                ),
                None,
            )
            if selected is None:
                errors.append("[prod] shadow scope must match a complete reviewed stage")
            else:
                prod_scope = {name: (value, prod_scope[name][1]) for name, value in selected.items()}
        for name, (expected_pusher, expected_listen) in (DEV_SHADOW_VALUES if env == "dev" else prod_scope).items():
            actual_pusher = pusher_env[name].value if name in pusher_env else None
            actual_listen = listen_env[name].value if name in listen_env else None
            if (actual_pusher, actual_listen) != (expected_pusher, expected_listen):
                errors.append(
                    f"[{env}] shadow scope {name} must be pusher={expected_pusher!r} "
                    f"listen={expected_listen!r}, got pusher={actual_pusher!r} listen={actual_listen!r}"
                )
        for name in sorted(shared):
            pusher_value = pusher_env[name].value
            listen_value = listen_env[name].value
            if pusher_value is None or listen_value is None:
                continue
            if pusher_value == listen_value:
                if name in allowed_value_diff:
                    errors.append(f"[{env}] SHARED_VALUE_DIFF_ALLOWED entry {name} now matches; remove it")
                continue
            if name in REQUIRED_IDENTICAL_LITERALS:
                continue
            if name not in allowed_value_diff:
                errors.append(
                    f"[{env}] unexplained literal value diff for shared env {name}: "
                    f"pusher={pusher_value!r} listen={listen_value!r}"
                )
        for name in sorted(allowed_value_diff - shared - LISTEN_ONLY_ZERO_OR_ABSENT):
            errors.append(f"[{env}] SHARED_VALUE_DIFF_ALLOWED entry {name} is not shared; remove it")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or '').partition('\n')[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Repository root (for hermetic fixture tests).",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    errors = validate_preflight(root)
    if errors:
        print("FAIL: pusher co-host env-diff gate", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("OK: pusher co-host env-diff gate passed.")
    for env in ENVIRONMENTS:
        try:
            pusher_env, _ = _read_values(root, "pusher", env)
            listen_env, _ = _read_values(root, "listen", env)
        except DiffError:
            continue
        print(
            f"- {env}: pusher={len(pusher_env)} listen={len(listen_env)} "
            f"listen-only-allowed={len(LISTEN_ONLY_ALLOWED[env])} "
            f"required-identical={len(REQUIRED_IDENTICAL_LITERALS)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
