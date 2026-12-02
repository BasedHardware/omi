"""Static-label v3 rollout and builder meters."""

import hashlib
import logging
import os
import time
from hashlib import sha256
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Lock

from prometheus_client import Counter, Histogram, Gauge

from config import reliability_experiments
from database.firestore_write_probe import count_committed_writes, probe_enabled, probe_installed
from utils.conversations.v3 import policy
from utils.conversations.v3.finish_stamp import FINISH_STAMP_PATHS

logger = logging.getLogger(__name__)

# Equal to config.conversations_v3.SPEECH_LANDED_FIELD (pinned by a unit test). Not imported: that module
# reaches database.conversations, and the batch GPU worker imports this module through the write probe.
SPEECH_LANDED_FIELD = 'v3_speech_landed_at'
_metric_warning_lock = Lock()
_metric_warning_logged = False


def owner_tag(uid):
    """The account in a log line: a short hash, never the id."""
    return hashlib.sha256(str(uid).encode()).hexdigest()[:12]


def safe_metric(fn: Callable[[], None]) -> None:
    """Treat telemetry as best effort, including its own warning log."""
    global _metric_warning_logged
    try:
        fn()
    except Exception as error:
        with _metric_warning_lock:
            if _metric_warning_logged:
                return
            _metric_warning_logged = True
        try:
            logger.warning('v3 reconcile telemetry failed exception_type=%s', type(error).__name__)
        except Exception:
            pass


RECONCILES = Counter('omi_conversations_v3_reconciles_total', 'Builder and processing outcomes', ['outcome'])
BLOCKED = Counter(
    'omi_conversations_v3_blocked_total', 'Deterministic reconcile conflicts parked behind owner backoff', ['reason']
)
RACES = Counter(
    'omi_conversations_v3_races_total',
    'Retryable reconcile outcomes answered with a coalesced wake or a task retry',
    ['reason'],
)
CREATED_DELIVERIES = Counter(
    'omi_conversations_v3_created_deliveries_total',
    'Conversation-created integration deliveries for derived conversations',
    ['outcome'],
)
MEMORY_EXTRACTIONS = Counter(
    'omi_conversations_v3_memory_extractions_total',
    'Memory extraction and redrive outcomes for work owed by a summary pass',
    ['outcome'],
)
STAGE_HANDOFFS = Counter(
    'omi_conversations_v3_stage_handoffs_total',
    'How a conversation stage was started after the one before it: enqueued to its queue or run in the same task',
    ['stage', 'mode'],
)
WINDOW_CAP_CUTS = Counter(
    'omi_conversations_v3_window_cap_cuts_total', 'Cap boundaries that created a successor in a live projection'
)
ADOPTED = Counter('omi_conversations_v3_adopted_total', 'Existing derived rows adopted as a replanned prior')
PENDING_AGE = Histogram(
    'omi_conversations_v3_pending_age_seconds', 'Pending recording age', buckets=(60, 300, 600, 1800, 3600, 86400)
)
# The sweep above only sees records at least ten minutes old, in whatever revision runs the
# scheduler request. The trial guard needs the age of the pending rows a builder pass actually
# loads, so it can compare matched builder work between the one-worker and two-worker arms.
# Buckets sit around the 10-30 minute region the pending wait is expected in, with one open end;
# one observation per eligible pending row per live pass, so a row retried across passes is
# counted again by design (pass-weighted, not distinct-recording age).
LIVE_PENDING_AGE_BUCKETS = (30, 60, 120, 300, 600, 900, 1800, 3600)
LIVE_PENDING_AGE = Histogram(
    'omi_conversations_v3_live_pending_age_seconds',
    'Age of already-loaded v3 pending recordings at a live builder pass',
    buckets=LIVE_PENDING_AGE_BUCKETS,
)


def observe_live_pending_age(rows, now):
    """One sample per loaded, builder-eligible pending row. No read, no identity, no path."""
    for row in rows:
        try:
            if not row.get('v3_pending'):
                continue
            since = row.get('v3_pending_since')
            if not isinstance(since, datetime):
                continue
            LIVE_PENDING_AGE.observe(max(0.0, (now - since).total_seconds()))
        except Exception:
            # Best effort like the other meters: a malformed row must not cost the pass.
            continue


VISIBLE_LATENCY = Histogram(
    'omi_conversations_v3_first_speech_to_visible_seconds',
    'First durable speech landing to first visible projection',
    buckets=(1, 5, 15, 30, 60, 120, 180, 300, 600, 1800, 3600),
)


def observe_projection_rows(rows, existing):
    for row in rows:
        prior = existing.get(row['id']) or {}
        if (
            not row.get('home_hidden')
            and row.get('home_hidden_reason') == 'wearer_recognition_uncertain'
            and (prior.get('home_hidden') or prior.get('home_hidden_reason') != 'wearer_recognition_uncertain')
        ):
            safe_metric(lambda: UNCERTAIN_SHOWN.inc())


FIRST_LANDING_FIELD = 'v3_first_speech_landed_at'
SOURCE_DISPOSITION_FIELD = 'v3_source_disposition'
PROTECTION_LEVELS = ('standard', 'enhanced', 'private', 'other')
SOURCES_ACKNOWLEDGED_UNPLACED = Counter(
    'omi_conversations_v3_sources_acknowledged_unplaced_total',
    'Committed pending clears of unplaced content-bearing sources without a disposition',
    ['reason', 'protection_level'],
)
SOURCE_UNREADABLE = Counter(
    'omi_conversations_v3_source_unreadable_total',
    'Failed v3 source reads by bounded exception type, protection level and stored codec',
    ['exception_type', 'protection_level', 'codec'],
)
SOURCES_LANDED = Counter(
    'omi_conversations_v3_sources_landed_total',
    'Recordings with their first committed speech landing',
    ['source', 'protection_level'],
)
SOURCES_PLACED = Counter(
    'omi_conversations_v3_sources_placed_total',
    'Recordings with their first committed card claim',
    ['source', 'protection_level'],
)
SOURCE_ORPHANS = Gauge(
    'omi_conversations_v3_source_orphans',
    'Unclaimed, non-pending, non-terminal content-bearing recordings past 30 minutes',
    ['protection_level'],
)
PENDANT_CANARY = Counter(
    'omi_conversations_v3_pendant_canary_total',
    'Speech landings and new cards for the configured internal pendant',
    ['event'],
)
for _event in ('landed', 'card'):
    PENDANT_CANARY.labels(_event)
for _level in PROTECTION_LEVELS:
    SOURCES_ACKNOWLEDGED_UNPLACED.labels('no_claim', _level)
    SOURCES_ACKNOWLEDGED_UNPLACED.labels('unreadable', _level)
    SOURCES_LANDED.labels('omi', _level)
    SOURCES_PLACED.labels('omi', _level)

_unreadable_lock = Lock()
_last_unreadable_log = {}


def protection_level(row):
    level = row.get('data_protection_level') or 'standard'
    return level if level in PROTECTION_LEVELS else 'other'


def source_labels(row):
    source = getattr(row.get('source'), 'value', row.get('source'))
    return (source if source in ('omi', 'phone', 'desktop', 'sdcard') else 'other', protection_level(row))


def source_has_content(row):
    # Batch custody stamps has_content for audio before the transcript arrives.
    return bool(
        row.get('transcript_segments') or (row.get('has_content') and not policy.awaiting_batch_transcript(row))
    )


def source_terminal(row):
    return bool(
        row.get('deleted')
        or row.get('discarded')
        or row.get('sync_merged_into')
        or row.get('data_protection_level') == 'private'
        or row.get(SOURCE_DISPOSITION_FIELD)
        or policy.transcription_failed(row)
    )


def source_unreadable(uid, row, exception_type):
    raw = row.get('transcript_segments')
    codec = (
        'pointer' if isinstance(raw, dict) else 'compressed' if row.get('transcript_segments_compressed') else 'inline'
    )
    labels = (exception_type, protection_level(row), codec)
    SOURCE_UNREADABLE.labels(*labels).inc()
    now = time.monotonic()
    with _unreadable_lock:
        if now - _last_unreadable_log.get(labels, float('-inf')) < 60:
            return
        _last_unreadable_log[labels] = now
    logger.warning(
        'event=v3_source_unreadable uid_hash=%s exception_type=%s protection_level=%s codec=%s',
        sha256(uid.encode()).hexdigest()[:16],
        *labels
    )


def canary_event(uid, event):
    canary = os.getenv('CONVERSATIONS_V3_PENDANT_CANARY_UID_SHA256')
    if canary and sha256(uid.encode()).hexdigest() == canary:
        PENDANT_CANARY.labels(event).inc()


def source_landed(uid, labels):
    SOURCES_LANDED.labels(*labels).inc()
    if labels[0] == 'omi':
        canary_event(uid, 'landed')


def stamp_first_landing(before, patch, *, has_speech, had_speech):
    # Some empty seeds already carry a landing clock. Existing speech and a prior clock
    # together distinguish older recordings that already landed before this metric shipped.
    if (
        has_speech
        and patch.get(SPEECH_LANDED_FIELD)
        and not before.get(FIRST_LANDING_FIELD)
        and not (had_speech and before.get(SPEECH_LANDED_FIELD))
    ):
        patch[FIRST_LANDING_FIELD] = patch[SPEECH_LANDED_FIELD]
        return source_labels({**before, **patch})
    return None


MANUAL_END_HOME = Counter(
    'omi_conversations_v3_manual_end_home_total',
    'First successful processing settlement of each live derived manual-end row, by Home visibility and kind',
    ['visibility', 'kind'],
)
MANUAL_END_KINDS = ('conversation', 'media', 'background', 'other')
for outcome in ('visible', 'hidden'):
    for kind in MANUAL_END_KINDS:
        MANUAL_END_HOME.labels(outcome, kind)

FINISH_NO_POINTER = Counter(
    'omi_conversations_v3_finish_no_pointer_total',
    'No-pointer Finish API outcomes, whole-record batch resolution, and first settlement',
    ['outcome'],
)
for outcome in (
    'cut',
    'already_cut',
    'already_empty',
    'resolved_empty',
    'requested',
    'already_requested',
    'request_conflict',
    'no_live_window',
    'disabled',
    'owner_not_enabled',
    'recording_lookup_capped',
    'window_lookup_capped',
    'recording_ambiguous',
    'recording_ineligible',
    'recording_requested',
    'recording_cut',
    'named_recording_cut',
    'named_recording_requested',
    'newer_recording_cut',
    'newer_recording_requested',
    'newer_already_cut',
    'newer_already_requested',
    'newer_resolved_empty',
    'newer_consumed',
    'newer_recording_ineligible',
    'newer_dual_cut',
    'newer_dual_requested',
    'newer_dual_consumed',
    'newer_dual_already_cut',
    'newer_dual_already_requested',
    'newer_dual_already_empty',
    'newer_dual_resolved_empty',
    'named_not_finishable',
    'named_superseded',
    'already_visible',
    'no_recording',
    'batch_disabled',
    'batch_unavailable',
    'consumed',
    'whole_record_consumed',
    'whole_record_resolved_empty',
    'whole_record_redirected',
    'settled',
):
    FINISH_NO_POINTER.labels(outcome)

# A newer capture the live-window Finish selected but whose recording-scoped Finish declined (it wrote nothing), so the
# window tail took the cut and answered. FINISH_NO_POINTER counts that answer as the tail's outcome.
FINISH_NEWER_DECLINED_REASONS = ('already_empty', 'batch_unavailable', 'batch_disabled', 'recording_ineligible')
FINISH_NEWER_DECLINED = Counter(
    'omi_conversations_v3_finish_newer_declined_total',
    'Live-window Finish newer captures that declined the cut, so the window tail answered, by decline reason',
    ['reason'],
)
for reason in FINISH_NEWER_DECLINED_REASONS:
    FINISH_NEWER_DECLINED.labels(reason)

SUMMARY_SECONDS_BUCKETS = (5, 10, 20, 30, 60, 120, 300, 600, 1800, 3600, 7200, 21600)
FINISH_SECONDS_BUCKETS = SUMMARY_SECONDS_BUCKETS[:-1]
TRACKED_EXPERIMENTS = (
    reliability_experiments.FAST_END_FEEDBACK_FLAG_KEY,
    reliability_experiments.MANUAL_END_LANDING_WAKE_FLAG_KEY,
)
EXPERIMENT_ARMS = ('off', 'on')


def experiment_arm(experiment, uid):
    return 'on' if reliability_experiments.enabled(experiment, uid) else 'off'


def _observe_by_experiment(histogram, kind, seconds, uid):
    for experiment in TRACKED_EXPERIMENTS:
        histogram.labels(kind, experiment, experiment_arm(experiment, uid)).observe(seconds)


# One sample per eligible Finish at its first visible Home settlement. Stale stamps are dropped.
FINISH_TO_VISIBLE = Histogram(
    'omi_conversations_v3_finish_to_visible_seconds',
    'Finish request to first settlement as a visible Home card, by Finish path',
    ['path'],
    buckets=FINISH_SECONDS_BUCKETS,
)
FINISH_TO_VISIBLE_BY_ARM = Histogram(
    'omi_conversations_v3_finish_to_visible_by_arm_seconds',
    'Finish request to first visible Home settlement, by Finish path and experiment arm',
    ['path', 'experiment', 'arm'],
    buckets=FINISH_SECONDS_BUCKETS,
)
for path in FINISH_STAMP_PATHS:
    FINISH_TO_VISIBLE.labels(path)
    for experiment in TRACKED_EXPERIMENTS:
        for arm_name in EXPERIMENT_ARMS:
            FINISH_TO_VISIBLE_BY_ARM.labels(path, experiment, arm_name)


def observe_finish_to_visible(path, seconds, uid):
    FINISH_TO_VISIBLE.labels(path).observe(seconds)
    _observe_by_experiment(FINISH_TO_VISIBLE_BY_ARM, path, seconds, uid)


BATCH_MANUAL_END = Counter(
    'omi_conversations_v3_batch_manual_end_total',
    'Manual-end requests of audio-only v3 recordings at record admission, by what admission did with them',
    ['outcome'],
)
for outcome in ('promoted', 'fast_finish', 'multi_unit_deferred', 'not_promoted', 'error'):
    BATCH_MANUAL_END.labels(outcome)

FINISH_HELD = Counter(
    'omi_conversations_v3_finish_held_total',
    'Builder passes that kept a manual-end cut open while its own or a preceding batch transcript was pending',
)

_settle_older = None
_settle_older_lock = Lock()


def settle_older():
    """Builder passes that left an older, unplaced stretch out while its recently landed speech settled (#26771).

    Registered on its first use, so ``/metrics`` has no such series while no owner is on
    CONVERSATIONS_V3_SETTLE_OLDER_OWNERS."""
    global _settle_older
    with _settle_older_lock:
        if _settle_older is None:
            _settle_older = Counter(
                'omi_conversations_v3_settle_older_total',
                'Builder passes that left an older, unplaced stretch out while its recently landed speech settled',
            )
        return _settle_older


FINISH_LANDING_WAKES = Counter(
    'omi_conversations_v3_finish_landing_wakes_total',
    'Results of signaling the live builder when a transcript awaited by a manual End lands',
    ['outcome'],
)
for outcome in ('waiting', 'enqueued', 'deduped', 'arm_error', 'signal_error', 'dispatch_error', 'measurement_error'):
    FINISH_LANDING_WAKES.labels(outcome)

FINISH_LANDING_TO_BUILDER = Histogram(
    'omi_conversations_v3_finish_landing_to_builder_seconds',
    'Triggering batch transcript commit to builder lease acquired for a held manual End',
    buckets=(0.25, 0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300),
)

FINISH_LANDING_TO_RELEASE = Histogram(
    'omi_conversations_v3_finish_landing_to_release_by_arm_seconds',
    'Latest awaited transcript landing to the builder snapshot that released the held manual End',
    ['arm'],
    buckets=(0.25, 0.5, 1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600, 900),
)
FINISH_LANDING_HELD_CUTS = Counter(
    'omi_conversations_v3_finish_landing_held_cuts_total',
    'Distinct held manual Ends registered for landing measurement',
    ['arm'],
)
FINISH_LANDING_EXTRA_TASKS = Counter(
    'omi_conversations_v3_finish_landing_extra_tasks_total',
    'Additional cut-named landing wakes created for held manual Ends',
    ['arm'],
)
for arm_name in EXPERIMENT_ARMS:
    FINISH_LANDING_TO_RELEASE.labels(arm_name)
    FINISH_LANDING_HELD_CUTS.labels(arm_name)
    FINISH_LANDING_EXTRA_TASKS.labels(arm_name)


# One sample per first stored summary: the conversation's end (the End a person pressed, else its last
# speech, so an automatic close includes the silence that closed it) to the summary write. Rewrites and
# backfilled rows are not observed: their end is old by construction.
SUMMARY_LATENCY_ENDS = ('manual', 'auto')
SUMMARY_LATENCY = Histogram(
    'omi_conversations_v3_end_to_summary_seconds',
    'Conversation end to its first stored summary, by how the conversation ended',
    ['end'],
    buckets=SUMMARY_SECONDS_BUCKETS,
)
SUMMARY_LATENCY_BY_ARM = Histogram(
    'omi_conversations_v3_end_to_summary_by_arm_seconds',
    'Legacy end-to-summary processing latency by end and experiment arm',
    ['end', 'experiment', 'arm'],
    buckets=SUMMARY_SECONDS_BUCKETS,
)
SERVER_TO_SUMMARY = Histogram(
    'omi_conversations_v3_end_or_landing_to_summary_seconds',
    'Later of conversation end and transcript landing to the first stored summary',
    ['end'],
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_TO_DONE = Histogram(
    'omi_conversations_v3_end_to_done_shown_seconds',
    'Conversation end to the first committed done tile with a summary, by end and display path',
    ['end', 'path'],
    buckets=SUMMARY_SECONDS_BUCKETS,
)
SUMMARY_WAIT = Counter(
    'omi_conversations_v3_summary_wait_total',
    'Summary wait route answers by requested stage and response state',
    ['until', 'result'],
)
for end in SUMMARY_LATENCY_ENDS:
    SUMMARY_LATENCY.labels(end)
    for experiment in TRACKED_EXPERIMENTS:
        for arm_name in EXPERIMENT_ARMS:
            SUMMARY_LATENCY_BY_ARM.labels(end, experiment, arm_name)


def summary_latency_eligible(row):
    return not (row.get('backfilled') or row.get('v3_rewrites'))


def observe_summary_latency(row, manual, now, uid=None):
    if not summary_latency_eligible(row):
        return
    end = 'manual' if manual else 'auto'
    seconds = max(0, (now - row['finished_at']).total_seconds())
    SUMMARY_LATENCY.labels(end).observe(seconds)
    _observe_by_experiment(SUMMARY_LATENCY_BY_ARM, end, seconds, uid)


# An outline's overview also sets summary_output_present. The real notes write owns its own
# receipt, so a retry before v3_notes_written is set cannot count the same summary again.
FIRST_SUMMARY_STORED_FIELD = 'v3_first_summary_stored'
# A retry can put an early-done tile back into writing before normal processing settles.
EARLY_DONE_FIELD = 'v3_summary_shown_early'


def first_summary_store(row):
    return bool(
        row.get('v3_derived')
        and summary_latency_eligible(row)
        and not (
            row.get('v3_notes_written')
            or row.get('summary_completed_at')
            or row.get(FIRST_SUMMARY_STORED_FIELD)
            or row.get(EARLY_DONE_FIELD)
        )
    )


def has_committed_summary(row):
    return bool(row.get(FIRST_SUMMARY_STORED_FIELD) or row.get('summary_completed_at'))


def first_summary_display(row):
    return bool(
        row.get('v3_derived')
        and summary_latency_eligible(row)
        and row.get('tile_state') != 'done'
        and not (row.get('v3_notes_written') or row.get(EARLY_DONE_FIELD))
    )


def _end_clock(row):
    finished = row.get('finished_at')
    if row.get('manual_end'):
        # The owner cut carries the app End instant. A recording-scoped Finish has its request
        # stamp when available. Older manual-end rows only have the speech-derived end.
        return (
            'manual',
            policy.capture_clock(row.get('v3_manual_cut_at')) or policy.finish_requested_at(row) or finished,
        )
    return 'auto', finished


def observe_server_to_summary(row, now):
    end, ended_at = _end_clock(row)
    landed_at = row.get(SPEECH_LANDED_FIELD)
    # A source transcript transaction stamps this clock, and the builder carries the latest stamp from
    # the sources used by this window. Pending/admission stamps on the summary row can be written after
    # grouping and would hide that time. Older projections without a landing stamp do not enter this series.
    if isinstance(ended_at, datetime) and isinstance(landed_at, datetime):
        SERVER_TO_SUMMARY.labels(end).observe(max(0, (now - max(ended_at, landed_at)).total_seconds()))


def observe_end_to_done(row, path):
    end, ended_at = _end_clock(row)
    if isinstance(ended_at, datetime):
        END_TO_DONE.labels(end, path).observe(max(0, (datetime.now(timezone.utc) - ended_at).total_seconds()))


def observe_summary_wait(until, result):
    if until in ('outline', 'summary') and result in ('ready', 'outline', 'timeout', 'off'):
        safe_metric(lambda: SUMMARY_WAIT.labels(until, result).inc())


# The max gives each settled group one sample. At the candidate thresholds, use the last
# representable smaller gap (datetime has microsecond resolution) to count gap >= threshold.
SPEECH_GAP_BUCKETS = (0, 30, 60, 90, 119.999999, 179.999999, 239.999999, 300, 450, 600, 1800)
SPEECH_GAP = Histogram(
    'omi_conversations_v3_speech_gap_seconds',
    'Positive gaps between consecutive speech intervals within settled builder groups',
    buckets=SPEECH_GAP_BUCKETS,
)
MAX_SPEECH_GAP = Histogram(
    'omi_conversations_v3_group_max_speech_gap_seconds',
    'Largest speech gap per settled builder group, zero for groups without a gap',
    buckets=SPEECH_GAP_BUCKETS,
)


def observe_speech_gaps(gaps):
    largest = 0.0
    for gap in gaps:
        SPEECH_GAP.observe(gap)
        largest = max(largest, gap)
    MAX_SPEECH_GAP.observe(largest)


SUMMARY_WRITES = Counter('omi_conversations_v3_summary_writes_total', 'First writes and late rewrites', ['kind'])
WORD_FLOOR_COMPLETIONS = Counter(
    'omi_conversations_v3_word_floor_completions_total',
    'First automatic v3 processing settlements containing Han, kana, Hangul or Thai letters',
    ['method', 'floor'],
)
# Initialize each series so a later first occurrence has a zero baseline.
for method in ('legacy', 'script_aware'):
    for floor in ('below', 'met'):
        WORD_FLOOR_COMPLETIONS.labels(method, floor)

MODEL_CALLS = Counter('omi_conversations_v3_model_calls_total', 'Metered model calls', ['kind'])
# visited: the stored outline was in the list as main writes it. kept: only experiment outline_keep_stored
# kept it, and the pass would otherwise have asked the model (a call saved). kept_open: kept, on a stretch
# that is not ready for an outline, where main shows a placeholder instead.
OUTLINE_REUSE = Counter(
    'omi_conversations_v3_outline_reuse_total', 'Stretches answered from the stored outline list', ['source']
)
NON_V3 = Gauge(
    'omi_conversations_v3_active_pendant_users_legacy',
    'Daily active pendant users whose latest capture is not a recording',
)
EPISODE_CALLS = Counter(
    'omi_episode_endpoint_calls_total',
    'Episode calls during v3 migration',
    ['endpoint', 'app_channel', 'app_version', 'v3'],
)

UNCERTAIN_SHOWN = Counter(
    "omi_conversations_v3_uncertain_recognition_shown_total",
    "Committed windows shown because wearer recognition is uncertain",
)


TERMINAL_FAILURES = Counter(
    'omi_conversations_v3_terminal_failures_total', 'Committed v3 failure transitions', ['reason']
)


def outline_reused(source):
    safe_metric(lambda: OUTLINE_REUSE.labels(source).inc())


def terminal_failure(reason):
    TERMINAL_FAILURES.labels(
        reason if reason in {'outline', 'transcription', 'attempts_exhausted'} else 'processing'
    ).inc()


def observe_word_floor(legacy_below: bool, script_aware_below: bool) -> None:
    for method, below in (('legacy', legacy_below), ('script_aware', script_aware_below)):
        WORD_FLOOR_COMPLETIONS.labels(method, 'below' if below else 'met').inc()


AUDIO_PURGES = Counter(
    'omi_conversations_v3_audio_purges_total',
    'Released-recording audio purge steps: custody invalidated, held, intake purge pending or failed, audio erased',
    ['outcome'],
)
for outcome in ('custody_invalidated', 'held', 'intakes_pending', 'intakes_failed', 'erased'):
    AUDIO_PURGES.labels(outcome)


PROJECTION_ROWS = Histogram(
    'omi_conversations_v3_projection_rows',
    'Distinct conversation rows written or skipped per completed projection or pending mark, for nonzero outcomes',
    ['caller', 'outcome'],
    buckets=(0, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 90, 130),
)


def projection_writes(caller, written, skipped):
    if written:
        safe_metric(lambda: PROJECTION_ROWS.labels(caller, 'written').observe(written))
    if skipped:
        safe_metric(lambda: PROJECTION_ROWS.labels(caller, 'skipped').observe(skipped))


EQUALITY_UNAVAILABLE = Counter(
    'omi_conversations_v3_equality_unavailable_total',
    'Comparisons that could not establish equality and fell back to a write',
)


RECONCILE_BILLED_WRITES = Histogram(
    'omi_conversations_v3_reconcile_billed_writes',
    'Confirmed Firestore writes per builder pass chain including leases and commit-hook writes',
    ['caller'],
    buckets=(0, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 90, 130),
)


PASS_STAGE_SECONDS = Histogram(
    'omi_conversations_v3_pass_stage_seconds',
    'Wall-clock seconds of one builder pass chain by stage (pass_timing.py); stage total is the whole chain',
    ['caller', 'stage'],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 40, 80, 160),
)


RECONCILE_PROBE_MISSING = Counter(
    'omi_conversations_v3_reconcile_probe_missing_total',
    'Builder pass chains without an installed Firestore write probe when enabled',
)


@contextmanager
def measure_reconcile_writes(caller):
    if not probe_enabled():
        yield
        return
    if not probe_installed():
        safe_metric(lambda: RECONCILE_PROBE_MISSING.inc())
        yield
        return
    with count_committed_writes() as writes:
        try:
            yield
        finally:
            safe_metric(lambda: RECONCILE_BILLED_WRITES.labels(caller).observe(writes.total))
