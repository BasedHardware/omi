"""Allowlist of live E1/E2 ops_kill reads. True means the feature may run.

Worker-only ops switches remain in E1b. Process startup/auth/capacity config is
not per-unit rollout policy. Every entry here must match the flag registry.
"""

from collections import OrderedDict
import json
import logging
import math
import os
from threading import Lock

KILL_SWITCHES = {
    'AUDIO_LINK_CLEANUP_ENABLED': True,
    'SYNC_ARCHIVE_FOLLOWUP_ENABLED': True,
    'SYNC_LEGACY_CONFLICT_WAIT_ENABLED': True,
    'CLOUD_ADMISSION_GATE_ENABLED': False,
    'GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED': False,
    'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED': True,
    'BATCH_RESULT_PROTOCOL_GUARD_ENABLED': True,
    'BATCH_ALLOWANCE_PARK_ENABLED': True,
    'BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED': True,
    'BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED': True,
    'BATCH_IDLE_BACKLOG_OPEN_EXEMPT': True,
    'BATCH_ALLOWANCE_INTAKE_PARK_ENABLED': True,
    # SCA-7612: a free owner's Go-held sync audio is bounded by the edge's monthly allowance, not parked.
    'BATCH_FREE_MONTHLY_GRANT_ENABLED': True,
    # SCA-7612: off makes the held-audio review a dry run; a paid save then releases as workerd's own plan read allows.
    'BATCH_GO_COVER_RELEASE_ENABLED': True,
    'GO_SESSION_AUDIO_QUIET_LISTING_ENABLED': True,
    # SCA-7612: debit Go's ordinary sync speech to the usage ledger so every reader sees it.
    'BATCH_GO_USAGE_PUBLISH_ENABLED': True,
    'BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED': True,
    'BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED': True,
    'BATCH_ALLOWANCE_HELD_SUMMARY_ENABLED': True,
    'BATCH_PIPELINE_FRESH_GUARD_ENABLED': True,
    'BATCH_PIPELINE_DELIVERED_SHARE_ENABLED': True,
    'BATCH_PIPELINE_PROJECTION_HOLD_LOG_ENABLED': False,
    'BATCH_TIMELINESS_ALL_TIME_COUNTS_ENABLED': False,
    'BATCH_WAL_PAIR_SAMPLE_ENABLED': False,
    'CONVERSATION_TERMINAL_FAMILY_MODE': True,
    'BATCH_HELD_DEAD_LETTER_ENABLED': True,
    'BATCH_PARKED_JOB_SWEEPER_ENABLED': True,
    'BATCH_PIPELINE_LEADER_LEASE_ENABLED': True,
    'BATCH_PIPELINE_RECOVERY_TASKS_ENABLED': True,
    'BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED': True,
    'BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED': True,
    'BATCH_PIPELINE_OWNER_CHAIN_PROJECTION_ENABLED': True,
    'BATCH_PIPELINE_DEFER_NATIVE_PROJECTION_AUDIO_PREFETCH_ENABLED': True,
    'BATCH_PIPELINE_RECOVERED_MERGE_RELEASE_ENABLED': True,
    'BATCH_PIPELINE_RECOVERY_OWNER_ONLY_ENABLED': True,
    'BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED': True,
    'BATCH_PROVIDER_RUNNING_STABLE_WAKE_ENABLED': True,
    'BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED': True,
    'BATCH_PIPELINE_MERGE_QUEUED_GPU_FRESH_BYPASS_ENABLED': True,
    'BATCH_PIPELINE_MERGE_STALE_HEAD_PROMOTE_ENABLED': True,
    'BATCH_PIPELINE_MERGE_AGED_GPU_RELEASE_ENABLED': True,
    'BATCH_PIPELINE_READY_DISCOVERY_CURSOR_ENABLED': True,
    'BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED': True,
    'BATCH_PIPELINE_SWEEP_OWNER_CHAIN_ENABLED': True,
    'BATCH_PIPELINE_PROJECTION_PREDECESSOR_REPLAY_ENABLED': True,
    'BATCH_PIPELINE_PROJECTION_PENDING_PAGE_ENABLED': True,
    'BATCH_PIPELINE_PROJECTION_FOLLOWUP_PAGE_ENABLED': True,
    'BATCH_PIPELINE_FOLLOWUP_EARLY_COALESCE_ENABLED': True,
    'BATCH_PIPELINE_FOLLOWUP_CLAIMED_SIBLING_SKIP_ENABLED': True,
    'BATCH_PIPELINE_FOLLOWUP_SIBLING_PRECHECK_ENABLED': True,
    'BATCH_PIPELINE_PROJECTION_HOLD_UNCHANGED_SKIP_ENABLED': True,
    'BATCH_PROJECTION_OUTBOX': True,
    'BATCH_PROJECTION_FINISH_ASYNC_SKIP_ENABLED': True,
    'BATCH_PIPELINE_OWNER_DRAIN_ENABLED': True,
    'BATCH_PIPELINE_SERVING_PROJECTION_SWEEP': True,
    'BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_ENABLED': False,
    'BATCH_PIPELINE_PROJECTION_RESTORABLE_CAP_EXPIRY_ENABLED': False,
    'BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_WAKE_ENABLED': True,
    'PROJECTION_DRAIN_CLAIM_AWARE': True,
    'PROJECTION_DRAIN_PRIVACY_BACKOFF': True,
    'PROJECTION_DRAIN_LIVE_TARGET_BACKOFF': True,
    'PROJECTION_PRIVACY_REFUSAL_RESUME': True,
    # #28140: a gone-target chain head parks (quarantine_held) or aliases an empty canonical.
    'BATCH_PIPELINE_PROJECTION_GONE_TARGET_HEAD_ENABLED': True,
    'BATCH_PIPELINE_PROJECTION_INDEX_DEFERRED_ENABLED': True,
    'PARAKEET_WINDOW_STRANDED_DRIFT_SETTLE_ENABLED': True,
    'BATCH_PIPELINE_HELD_TERMINAL_STATUS_ENABLED': True,
    'BATCH_PIPELINE_RECOVERY_POLICY_REFRESH_ENABLED': True,
    'BATCH_PIPELINE_HELD_PARTIAL_ENABLED': True,
    'CONVERSATION_BATCH_PURGE_COALESCING_ENABLED': True,
    # Backlog state machine (config/backlog_state_machine.py). Defaults follow the
    # lead2 rule: ON only where the change just cuts wasted work or retries, OFF
    # where it changes custody, settle or expiry semantics.
    'CAPTURE_RETRY_CAP_ENFORCED': False,
    'BATCH_HELD_REDRIVE_COUNTER_ENABLED': True,
    'BATCH_HELD_REDRIVE_BUDGET_ENABLED': False,
    'BATCH_PIPELINE_RETAINED_DIGEST_HOLD_ENABLED': True,
    'BATCH_PIPELINE_RETAINED_OPUS_DIGEST_TOLERANCE_ENABLED': True,
    # SCA-6158: racer aliases stop waiting on the canonical upload's other units.
    'BATCH_SOURCE_RACER_UNSETTLED_LEDGER_ENABLED': True,
    # SCA-3363: batch-arrival realtime webhook and app dispatch.
    'BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED': True,
    # SCA-3664: native Finish in a Parakeet language stays on GPU; only unsupported languages use Soniox.
    'BATCH_NATIVE_FINISH_PARAKEET_FIRST_ENABLED': True,
    # SCA-10894: a Finish that runs out of retries registers its stored audio for transcription.
    'FINALIZATION_DEAD_LETTER_AUDIO_HANDOFF_ENABLED': True,
}
DISABLE_ONLY_SWITCHES = frozenset(
    {
        'BATCH_PIPELINE_LEADER_LEASE_ENABLED',
        'BATCH_PIPELINE_DEFER_NATIVE_PROJECTION_AUDIO_PREFETCH_ENABLED',
        'BATCH_PARKED_JOB_SWEEPER_ENABLED',
    }
)
# Trimmed, case-insensitive true means on; never use the capture-coverage
# serve-mode parser, which treats an unset default-off switch as on.
TRUE_ONLY_SWITCHES = frozenset(
    {
        'BATCH_GO_USAGE_PUBLISH_ENABLED',
        'CLOUD_ADMISSION_GATE_ENABLED',
        'CAPTURE_RETRY_CAP_ENFORCED',
        'BATCH_HELD_REDRIVE_COUNTER_ENABLED',
        'BATCH_HELD_REDRIVE_BUDGET_ENABLED',
    }
)
logger = logging.getLogger(__name__)
_MAX_LOGGED_SWITCHES = 1024
_last_logged: OrderedDict[tuple[str, str], bool] = OrderedDict()
_log_lock = Lock()


def _log_switch(env, policy_id: str, name: str, enabled: bool) -> None:
    message = 'event=batch_policy_kill_switch policy_id=%s switch=%s enabled=%s count=1'
    # SCA-3664: change-only by default (per-read INFO was 20.4 GiB/d); explicit false restores per-read logs.
    if env.get('BATCH_POLICY_KILL_SWITCH_LOG_ON_CHANGE_ENABLED', 'true').strip().lower() == 'false':
        logger.info(message, policy_id, name, enabled)
        return
    if not logger.isEnabledFor(logging.INFO):
        return
    key = (policy_id, name)
    with _log_lock:
        previous = _last_logged.get(key)
        _last_logged[key] = enabled
        _last_logged.move_to_end(key)
        if len(_last_logged) > _MAX_LOGGED_SWITCHES:
            _last_logged.popitem(last=False)
        if previous != enabled:
            logger.info(message + ' changed=%s', policy_id, name, enabled, 'false' if previous is None else 'true')


CLOUD_ADMISSION_ROLLOUT_KEY = 'cloud_admission_gate'
CLOUD_ADMISSION_MAX_SNAPSHOT_AGE_SECONDS = 300.0


def _cloud_admission_rule():
    """The live ``cloud_admission_gate`` rule when the env master is on and the rule is active, else None.

    Missing, inactive, unreadable or never-loaded all read as None, which is today's behaviour.
    """
    if not kill_switch('CLOUD_ADMISSION_GATE_ENABLED', log=False):
        return None
    try:
        from utils import omi_flags

        rule = omi_flags.snapshot().rules.get(CLOUD_ADMISSION_ROLLOUT_KEY)
        # A failed refresh keeps the last good snapshot for other flags. Here it reads as off (age is inf).
        if omi_flags.snapshot_age_seconds() > CLOUD_ADMISSION_MAX_SNAPSHOT_AGE_SECONDS:
            return None
    except Exception:
        return None
    return rule if rule is not None and rule.active else None


def validate_cloud_admission_payload(payload: str) -> float:
    """Reject invalid operator input before publishing the rule."""
    try:
        data = json.loads(payload)
    except (TypeError, ValueError, RecursionError):
        raise ValueError('expected JSON with full_rollout_percentage') from None
    if not isinstance(data, dict) or data.keys() != {'full_rollout_percentage'}:
        raise ValueError('expected only full_rollout_percentage')
    pct = data['full_rollout_percentage']
    if type(pct) not in (int, float) or not 0 <= pct <= 100 or not math.isfinite(pct):
        raise ValueError('full_rollout_percentage must be a finite number within 0..100')
    return float(pct)


def parse_cloud_admission_full_rollout_percentage(payload: str | None) -> float:
    if not payload:
        return 0.0
    try:
        return validate_cloud_admission_payload(payload)
    except ValueError:
        return 0.0


def cloud_admission_enabled(uid: str) -> bool:
    """Scope A covers Listen, intake, workers and uploads even without a phone-first header."""
    return cloud_admission_upload_scope(uid, phone_first=False) is not None


def cloud_admission_upload_scope(uid: str, phone_first: bool) -> str | None:
    """Named and full enrolment take precedence over the phone-first upload-only canary."""
    if not uid:
        return None
    rule = _cloud_admission_rule()
    if rule is None or uid in rule.deny_uids:
        return None
    if uid in rule.allow_uids:
        return 'named'
    try:
        from dataclasses import replace

        from utils import omi_flags

        # Both percentages use the same key and uid bucket. Server reads have no platform.
        full_pct = parse_cloud_admission_full_rollout_percentage(rule.payload)
        if full_pct > 0 and omi_flags.evaluate(replace(rule, rollout_percentage=full_pct, platforms=()), uid).enabled:
            return 'full'
        if phone_first and omi_flags.evaluate(replace(rule, platforms=()), uid).enabled:
            return 'percent'
    except Exception:
        return None
    return None


def kill_switch(name: str, *, policy_id: str = 'control', flags=None, log: bool = True) -> bool:
    if name not in KILL_SWITCHES:
        raise ValueError('unregistered live batch switch')
    env = os.environ if flags is None else flags
    if name == 'BATCH_WAL_PAIR_SAMPLE_ENABLED':
        # One-shot measurement requires literal opt-in even in capture-coverage serve mode.
        enabled = env.get(name) == 'true'
        if log:
            _log_switch(env, policy_id, name, enabled)
        return enabled
    if name == 'GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED':
        # This replay-only control must stay opt-in even in capture-coverage serve mode.
        enabled = env.get(name, '').lower() in ('true', '1', 'on')
        if log:
            _log_switch(env, policy_id, name, enabled)
        return enabled
    if name in TRUE_ONLY_SWITCHES:
        # Match the other true-only switches: trim and case-fold; unknown
        # values fail closed and unset uses the registered default.
        raw = env.get(name)
        enabled = KILL_SWITCHES[name] if raw is None else raw.strip().lower() == 'true'
        if log:
            _log_switch(env, policy_id, name, enabled)
        return enabled
    value = env.get(name, str(KILL_SWITCHES[name])).strip().lower()
    if name in {
        'BATCH_ALLOWANCE_PARK_ENABLED',
        'BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED',
        'BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED',
        'BATCH_IDLE_BACKLOG_OPEN_EXEMPT',
        'BATCH_ALLOWANCE_INTAKE_PARK_ENABLED',
        'BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED',
        'BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED',
        'BATCH_PIPELINE_SERVING_PROJECTION_SWEEP',
        'BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED',
        'PROJECTION_DRAIN_CLAIM_AWARE',
        'PROJECTION_DRAIN_PRIVACY_BACKOFF',
        'PROJECTION_DRAIN_LIVE_TARGET_BACKOFF',
        'PROJECTION_PRIVACY_REFUSAL_RESUME',
    }:
        enabled = value != 'off'
        if value in {'false', '0', 'no'}:
            logger.warning("only 'off' disables %s; value '%s' keeps it ON", name, value)
    elif name in {
        'SYNC_LEGACY_CONFLICT_WAIT_ENABLED',
        'CONVERSATION_TERMINAL_FAMILY_MODE',
        'BATCH_PIPELINE_FRESH_GUARD_ENABLED',
        'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED',
        'BATCH_PIPELINE_DELIVERED_SHARE_ENABLED',
        'BATCH_PROJECTION_OUTBOX',
        'BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED',
        'BATCH_PIPELINE_RETAINED_OPUS_DIGEST_TOLERANCE_ENABLED',
    }:
        enabled = value not in {'false', '0', 'off', 'no'}
    elif name == 'CONVERSATION_BATCH_PURGE_COALESCING_ENABLED':
        enabled = value not in {'false', '0', 'off', 'no'}
    elif name == 'PARAKEET_WINDOW_STRANDED_DRIFT_SETTLE_ENABLED':
        enabled = value not in {'false', '0', 'off'}
    else:
        enabled = value != 'false' if name in DISABLE_ONLY_SWITCHES else value == 'true'
    from config.refactor_switches import default_on

    # Preserve the explicit off-only controls and true-only pump selector
    # in every parser mode.
    if name not in {
        'BATCH_PARKED_JOB_SWEEPER_ENABLED',
        'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED',
        'CONVERSATION_BATCH_PURGE_COALESCING_ENABLED',
        'BATCH_ALLOWANCE_PARK_ENABLED',
        'BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED',
        'BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED',
        'BATCH_IDLE_BACKLOG_OPEN_EXEMPT',
        'BATCH_ALLOWANCE_INTAKE_PARK_ENABLED',
        'BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED',
        'BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED',
        'BATCH_PIPELINE_SERVING_PROJECTION_SWEEP',
        'BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_ENABLED',
        'BATCH_PIPELINE_PROJECTION_HOLD_LOG_ENABLED',
        'BATCH_TIMELINESS_ALL_TIME_COUNTS_ENABLED',
        'BATCH_PIPELINE_PROJECTION_RESTORABLE_CAP_EXPIRY_ENABLED',
        'BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED',
        'PROJECTION_DRAIN_CLAIM_AWARE',
        'PROJECTION_DRAIN_PRIVACY_BACKOFF',
        'PROJECTION_DRAIN_LIVE_TARGET_BACKOFF',
        'PROJECTION_PRIVACY_REFUSAL_RESUME',
    }:
        enabled = default_on(name, enabled, environ=env)
    # Dark observability callers suppress even the switch-read log when disabled.
    if log:
        _log_switch(env, policy_id, name, enabled)
    return enabled
