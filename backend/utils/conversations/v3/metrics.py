"""Static-label v3 rollout and builder meters."""

import hashlib
import logging
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Lock

from utils.observability import ambient as ambient_metrics
from prometheus_client import Counter, Histogram, Gauge

from config import reliability_experiments
from database.firestore_write_probe import count_committed_writes, probe_enabled, probe_installed
from utils.conversations.v3 import policy
from utils.conversations.v3.finish_stamp import FINISH_STAMP_PATHS
from utils.llm import flex_skip
from utils.observability.reasons import FlexSkipReason
from utils.summary_quality import valid_title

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
FINAL_REFUSALS = Counter(
    'omi_conversations_v3_reconcile_final_refusals_total',
    'Reconcile refusals observed on the configured last delivery, not confirmed Cloud Tasks deletions',
    ['task_type', 'reason'],
)
PARK_DECISIONS = Counter(
    'omi_conversations_v3_park_decisions_total',
    'Background park events by set-aside decision and rejected document kind',
    ['decision', 'rejected_kind'],
)
BACKOFF_OWNERS = Counter(
    'omi_conversations_v3_backoff_owners_total',
    'Owners parked over two hours with loaded pending speech, sampled at most once per owner per 75 minutes',
    ['reason'],
)
RECENT_SPEECH_BLOCKED = Counter(
    'omi_conversations_v3_recent_speech_blocked_total',
    'Confirmed background park events with recent unplaced speech in the loaded recordings',
    ['reason'],
)
BLOCKED = Counter(
    'omi_conversations_v3_blocked_total',
    'Deterministic reconcile conflicts parked behind owner backoff. An owner whose builder has committed nothing for '
    'a day parks about once an hour, so one hour of over_a_day parks is about how many owners stand still',
    ['reason', 'stopped'],
)
RECENT_SPEECH_BLOCKED.labels('account_deletion')
for _reason in (
    'document_too_large',
    'multiple_open_conversations',
    'recording_decode_unavailable',
    'request_too_large',
    'target_deleted',
    'target_exists',
    'v3_derived_budget',
    'v3_multipart_budget',
    'v3_multipart_writer_disabled',
    'v3_source_closure_budget',
):
    BACKOFF_OWNERS.labels(_reason)
    RECENT_SPEECH_BLOCKED.labels(_reason)
    BLOCKED.labels(_reason, 'over_a_day')  # From zero: increase() misses the first count of a new series.
SET_ASIDE = Counter(
    'omi_conversations_v3_set_aside_total',
    'Pending recordings a park set aside from seeding so the rest of the backlog is placed, by blocked reason; '
    'outcome full is a park whose list had no room. source_deleted counts recordings their owner deleted, and is no park',
    ['reason', 'outcome'],
)
# Export a baseline before the first deletion or unreadable backfill source.
for _outcome in ('set_aside', 'left'):
    SET_ASIDE.labels('source_deleted', _outcome)
# Count confirmed target retries once per committed window, including shared recordings.
TARGET_DELETED = SET_ASIDE.labels('target_deleted', 'terminal')
for _stopped in ('under_a_day', 'over_a_day'):
    BLOCKED.labels('backfill_source_unreadable', _stopped)

END_LOCK_WAIT_SECONDS = Histogram(
    'omi_conversations_v3_end_lock_wait_seconds',
    'Seconds the builder pass of a user End spent getting the account builder lock, by how it ended: free '
    '(not held), busy (held, answered at once), got or gave_up (after waiting, end_priority.py), stopped',
    ['outcome'],
    buckets=(0.25, 0.5, 1, 2, 3, 5, 8, 12),
)
END_LOCK_YIELDS = Counter(
    'omi_conversations_v3_end_lock_yields_total',
    'Background builder passes that met a waiting End before an outline model call, by what they did: '
    'yielded, capped (four yields in the 60-second window opened by the first yield) or redis_error',
    ['outcome'],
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
MEMORY_BUSY = Counter(
    'omi_conversations_v3_memory_busy_total',
    'Retryable memory route responses from the owner lock or conversation claim',
    ['reason'],
)
MEMORY_BUSY.labels('lock')
MEMORY_BUSY.labels('claim')

STAGE_HANDOFFS = Counter(
    'omi_conversations_v3_stage_handoffs_total',
    'How a conversation stage was started after the one before it: enqueued to its queue or run in the same task',
    ['stage', 'mode'],
)
WINDOW_CAP_CUTS = Counter(
    'omi_conversations_v3_window_cap_cuts_total', 'Cap boundaries that created a successor in a live projection'
)
ADOPTED = Counter('omi_conversations_v3_adopted_total', 'Existing derived rows adopted as a replanned prior')
QUARANTINED_PENDING = Counter(
    'omi_conversations_v3_quarantined_pending_total',
    'Stale pending recordings set aside at each sweep, including owners with other runnable work',
)
SWEEP_OUTSIDE_WINDOW = Gauge(
    'omi_conversations_v3_sweep_outside_window',
    'Pending recordings older than the recovery sweep window at the last count',
)
SWEEP_STEPS = Counter(
    'omi_conversations_v3_sweep_steps_total',
    'Recovery sweep phases: finished when a phase returned, failed per owner, row or phase that raised, '
    'stopped when consecutive failed wakes ended a phase early, paused when a switch kept the phase from running',
    ['phase', 'outcome'],
)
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
    'omi_conversations_v3_first_speech_to_visible_seconds', 'First speech to visible projection'
)


def observe_projection_rows(rows, existing, now):
    for row in rows:
        prior = existing.get(row['id']) or {}
        if (
            not row.get('home_hidden')
            and row.get('home_hidden_reason') == 'wearer_recognition_uncertain'
            and (prior.get('home_hidden') or prior.get('home_hidden_reason') != 'wearer_recognition_uncertain')
        ):
            safe_metric(lambda: UNCERTAIN_SHOWN.inc())
        if not row.get('home_hidden') and (row['id'] not in existing or prior.get('home_hidden')):
            safe_metric(lambda: VISIBLE_LATENCY.observe(max(0, (now - row['started_at']).total_seconds())))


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
    seconds = ambient_metrics.summary_seconds(row, now.timestamp())
    if seconds is not None:
        ambient_metrics.END_TO_SUMMARY.observe(seconds)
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


# End request series. One definition for every account: the start is the arrival of the End request at the
# server (utils/conversations/v3/end_requests.py), which every app build produces, never an instant only some
# experiment stores. An experiment arm is a label of the by-arm twins and changes nothing else. The row stamps
# below are written for every account and read by nothing but these series and offline comparisons.
END_REQUESTED_FIELD = 'v3_end_requested_at'
FIRST_TITLE_FIELD = 'v3_first_title_at'
EARLY_NAME_CALLS = Counter('omi_conversations_v3_early_name_calls_total', 'Early name gateway attempts')
EARLY_NAME_USD = Counter('omi_conversations_v3_early_name_usd_total', 'Luna cost from usage or the request ceiling')
EARLY_NAME_DELAY = Histogram(
    'omi_conversations_v3_early_name_delay_seconds',
    'Seconds after the quiet deadline',
    buckets=(1, 2, 5, 10, 20, 30, 60, 120, 300),
)
EARLY_NAME_TASKS = Counter('omi_conversations_v3_early_name_tasks_total', 'Early name tasks', ['outcome'])
END_REQUEST_RESULTS = ('matched', 'missing')
END_REQUEST_TO_SUMMARY = Histogram(
    'omi_conversations_v3_end_request_to_summary_seconds',
    'End request arrival to the first stored summary of a user-ended conversation',
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_REQUEST_TO_SUMMARY_BY_ARM = Histogram(
    'omi_conversations_v3_end_request_to_summary_by_arm_seconds',
    'End request arrival to the first stored summary of a user-ended conversation, by experiment arm',
    ['end', 'experiment', 'arm'],
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_REQUEST_TO_TITLE = Histogram(
    'omi_conversations_v3_end_request_to_title_seconds',
    'End request arrival to the first valid title of a user-ended conversation, zero when it was already titled',
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_REQUEST_TO_TITLE_BY_ARM = Histogram(
    'omi_conversations_v3_end_request_to_title_by_arm_seconds',
    'End request arrival to the first valid title of a user-ended conversation, by experiment arm',
    ['end', 'experiment', 'arm'],
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_REQUEST_MATCHES = Counter(
    'omi_conversations_v3_end_request_matches_total',
    'First stored summaries of user-ended conversations, by whether their End request was found',
    ['result'],
)
# End tap series. The app sends the instant the person pressed End with every End request, whatever its
# experiments (header ``end_requests.TAPPED_AT_HEADER``), so the wait between the tap and the request, which
# differs by experiment on the phone, is measured for every account by one rule. An app build from before the
# header sends none: its requests are counted ``absent`` and only the End request series above cover it.
END_TAPPED_FIELD = 'v3_end_tapped_at'
END_TAP_RESULTS = ('accepted', 'absent', 'malformed', 'ahead', 'stale')
# Up to the oldest tap that is accepted (end_requests.TAP_MAX_BEHIND).
TAP_TO_REQUEST_SECONDS_BUCKETS = (0.25, 0.5, 1, 2, 3, 5, 10, 30, 60, 120, 300, 600)
END_TAP_TO_REQUEST = Histogram(
    'omi_conversations_v3_end_tap_to_request_seconds',
    'End tap on the phone to the arrival of its End request at the server',
    buckets=TAP_TO_REQUEST_SECONDS_BUCKETS,
)
END_TAP_TO_REQUEST_BY_ARM = Histogram(
    'omi_conversations_v3_end_tap_to_request_by_arm_seconds',
    'End tap on the phone to the arrival of its End request at the server, by experiment arm',
    ['end', 'experiment', 'arm'],
    buckets=TAP_TO_REQUEST_SECONDS_BUCKETS,
)
END_TAP_TO_SUMMARY = Histogram(
    'omi_conversations_v3_end_tap_to_summary_seconds',
    'End tap on the phone to the first stored summary of a user-ended conversation',
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_TAP_TO_SUMMARY_BY_ARM = Histogram(
    'omi_conversations_v3_end_tap_to_summary_by_arm_seconds',
    'End tap on the phone to the first stored summary of a user-ended conversation, by experiment arm',
    ['end', 'experiment', 'arm'],
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_TAP_TO_TITLE = Histogram(
    'omi_conversations_v3_end_tap_to_title_seconds',
    'End tap on the phone to the first valid title of a user-ended conversation, zero when it was already titled',
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_TAP_TO_TITLE_BY_ARM = Histogram(
    'omi_conversations_v3_end_tap_to_title_by_arm_seconds',
    'End tap on the phone to the first valid title of a user-ended conversation, by experiment arm',
    ['end', 'experiment', 'arm'],
    buckets=SUMMARY_SECONDS_BUCKETS,
)
END_REQUEST_TAPS = Counter(
    'omi_conversations_v3_end_request_taps_total',
    'End requests by what they carried as the tap instant',
    ['result'],
)
for outcome in END_REQUEST_RESULTS:
    END_REQUEST_MATCHES.labels(outcome)
for outcome in END_TAP_RESULTS:
    END_REQUEST_TAPS.labels(outcome)
for experiment in TRACKED_EXPERIMENTS:
    for arm_name in EXPERIMENT_ARMS:
        END_REQUEST_TO_SUMMARY_BY_ARM.labels('manual', experiment, arm_name)
        END_REQUEST_TO_TITLE_BY_ARM.labels('manual', experiment, arm_name)
        END_TAP_TO_REQUEST_BY_ARM.labels('manual', experiment, arm_name)
        END_TAP_TO_SUMMARY_BY_ARM.labels('manual', experiment, arm_name)
        END_TAP_TO_TITLE_BY_ARM.labels('manual', experiment, arm_name)


def _stored_title(row):
    structured = row.get('structured')
    return structured.get('title') if isinstance(structured, dict) else None


def first_title_stamp(prior, write, now):
    """``{FIRST_TITLE_FIELD: now}`` for the write that gives a derived row its first valid title, else ``{}``.

    ``prior`` is the stored row (empty for a new one) and ``write`` what is about to be stored over it. An
    early name counts only when the finished card or an outline title replaces it. Never replace a stamp or backdate
    an existing finished title. Backfilled rows are left alone.
    """
    if (
        write.get('v3_derived', prior.get('v3_derived')) is not True
        or write.get('backfilled')
        or prior.get('backfilled')
    ):
        return {}
    if write.get(FIRST_TITLE_FIELD) or prior.get(FIRST_TITLE_FIELD):
        return {}
    early = prior.get(policy.LIVE_TITLE_STATE) == 'published'
    still_early = write.get(policy.LIVE_TITLE_STATE, 'published') == 'published'
    if early and still_early and write.get('status', prior.get('status')) == 'in_progress':
        return {}
    if (not early and valid_title(_stored_title(prior))) or not valid_title(_stored_title(write)):
        return {}
    return {FIRST_TITLE_FIELD: now}


def observe_end_tap(uid, result, arrived_at, tapped_at):
    """One call per End request: what it carried as the tap instant, and the wait from an accepted tap to
    the arrival. A tap the phone's clock puts slightly after the arrival counts as zero seconds."""
    END_REQUEST_TAPS.labels(result if result in END_TAP_RESULTS else 'malformed').inc()
    if tapped_at is None:
        return
    seconds = max(0.0, (arrived_at - tapped_at).total_seconds())
    END_TAP_TO_REQUEST.observe(seconds)
    _observe_by_experiment(END_TAP_TO_REQUEST_BY_ARM, 'manual', seconds, uid)


def observe_end_request(uid, requested_at, stored_at, title_at, tapped_at=None):
    """One call per first stored summary of a user-ended conversation.

    ``requested_at`` is the End request that ended it (None when none was found: counted, not timed),
    ``stored_at`` when the summary was stored, ``title_at`` when the row first had a valid title (None
    when that is not known). A title that was there before the request counts as zero seconds.
    ``tapped_at`` is the tap instant that request carried (None when it carried none): the End tap series
    take the same two samples from it, and the End request series are observed exactly as without it.
    """
    requested_at = policy.capture_clock(requested_at) if isinstance(requested_at, datetime) else None
    END_REQUEST_MATCHES.labels('matched' if requested_at else 'missing').inc()
    stored_at = policy.capture_clock(stored_at) if isinstance(stored_at, datetime) else None
    if requested_at is None or stored_at is None:
        return
    seconds = max(0.0, (stored_at - requested_at).total_seconds())
    END_REQUEST_TO_SUMMARY.observe(seconds)
    _observe_by_experiment(END_REQUEST_TO_SUMMARY_BY_ARM, 'manual', seconds, uid)
    title_at = policy.capture_clock(title_at) if isinstance(title_at, datetime) else None
    if title_at is not None:
        seconds = max(0.0, (title_at - requested_at).total_seconds())
        END_REQUEST_TO_TITLE.observe(seconds)
        _observe_by_experiment(END_REQUEST_TO_TITLE_BY_ARM, 'manual', seconds, uid)
    tapped_at = policy.capture_clock(tapped_at) if isinstance(tapped_at, datetime) else None
    if tapped_at is None:
        return
    seconds = max(0.0, (stored_at - tapped_at).total_seconds())
    END_TAP_TO_SUMMARY.observe(seconds)
    _observe_by_experiment(END_TAP_TO_SUMMARY_BY_ARM, 'manual', seconds, uid)
    if title_at is not None:
        seconds = max(0.0, (title_at - tapped_at).total_seconds())
        END_TAP_TO_TITLE.observe(seconds)
        _observe_by_experiment(END_TAP_TO_TITLE_BY_ARM, 'manual', seconds, uid)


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
# The first explicit open of a v3 conversation (first_open.py), by its age since it ended.
FIRST_OPEN_AGES = ('lt1h', '1to24h', '1to7d', 'gt7d')
FIRST_OPENS = Counter('omi_conversations_v3_first_opens_total', 'v3 conversations opened for the first time', ['age'])
for age in FIRST_OPEN_AGES:
    FIRST_OPENS.labels(age)
# visited: the stored outline was in the list as main writes it. kept: only experiment outline_keep_stored
# kept it, and the pass would otherwise have asked the model (a call saved). kept_open: kept, on a stretch
# that is not ready for an outline, where main shows a placeholder instead.
OUTLINE_REUSE = Counter(
    'omi_conversations_v3_outline_reuse_total', 'Stretches answered from the stored outline list', ['source']
)
# Outline model calls by why the pass asked (path) and why no stored outline answered (miss). It counts the same
# calls as MODEL_CALLS{kind="outline"}, so the two sum to the same total. The labels come from the pass's in-memory
# state (utils/conversations/v3/outline_calls.py, its PATHS and MISSES): bounded enums, never an account,
# conversation or content label.
OUTLINE_CALLS = Counter(
    'omi_conversations_v3_outline_calls_total',
    'Outline model calls by path (ready, on_open, retry) and miss reason (new, lines, background, preceding, '
    'failed, other)',
    ['path', 'miss'],
)
# Initialize each reachable series so a later first occurrence has a zero baseline.
OUTLINE_CALLS.labels('retry', 'failed')
for _path in ('ready', 'on_open'):
    for _miss in ('new', 'lines', 'background', 'preceding', 'other'):
        OUTLINE_CALLS.labels(_path, _miss)


def outline_called(labels):
    path, miss = labels or ('ready', 'other')
    safe_metric(lambda: OUTLINE_CALLS.labels(path, miss).inc())


# Which tier each builder outline dispatch took, and why Standard when it was not Flex
# (service._outline_route). Bounded enum, never an account or content label.
OUTLINE_ROUTES = (
    'flex',
    'claim_refused',
    'not_background',
    'unfinished',
    'manual_end',
    'publication_deadline',
    'pass_window',
)
OUTLINE_ROUTE = Counter(
    'omi_conversations_v3_outline_route_total',
    'Builder outline dispatches by route: flex, or the reason the call went to streaming Standard',
    ['route'],
)
for _route in OUTLINE_ROUTES:
    OUTLINE_ROUTE.labels(_route)


# The same decision on the cross-lane Flex skip counter. A refused claim already spent this outline's one
# background attempt; the other reasons mean a reader may be waiting for the stretch.
_OUTLINE_SKIPS = {
    'claim_refused': FlexSkipReason.SINGLE_DISPATCH,
    'not_background': FlexSkipReason.WAITED,
    'unfinished': FlexSkipReason.WAITED,
    'manual_end': FlexSkipReason.WAITED,
    'publication_deadline': FlexSkipReason.PASS_BUDGET_LOW,
    'pass_window': FlexSkipReason.PASS_BUDGET_LOW,
}


def outline_routed(route):
    safe_metric(lambda: OUTLINE_ROUTE.labels(route).inc())
    if route in _OUTLINE_SKIPS:
        safe_metric(lambda: flex_skip.record_feature('conversation_v3_outline', _OUTLINE_SKIPS[route]))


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
    'Released-recording audio purge steps: custody invalidated, held, intakes or Go speech unfinished, audio erased',
    ['outcome'],
)
for outcome in ('custody_invalidated', 'held', 'intakes_pending', 'intakes_failed', 'go_waiting', 'blocked', 'erased'):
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


OUTLINE_REPLAY = Counter(
    'omi_conversations_v3_outline_replay_total', 'Exact lookups after ordinary outline misses', ['result']
)
OUTLINE_REPLAY_INPUT = Counter(
    'omi_conversations_v3_outline_replay_estimated_input_tokens_total',
    'Estimated prompt text tokens avoided on exact replay (four characters per token)',
)


PURGE_CONTROL = Gauge(
    'omi_recording_purge_control',
    'Latest durable recording purge observation. Missing series are unknown.',
    ('measure',),
)
_PURGE_TOTALS = (
    'scanned',
    'due',
    'excluded',
    'approved',
    'admitted',
    'failed',
    'deferred',
    'retried',
    'settled',
    'quarantined',
    'unknown',
    'mismatch',
    'generations',
    'bytes',
) + tuple(
    'excluded_' + reason
    for reason in (
        'private',
        'owner',
        'owner_limit',
        'interval',
        'not_due',
        'intake',
        'intake_limit',
        'custody',
        'fanout',
        'go',
        'history',
        'listing',
        'claim',
        'prior_claim',
        'dependency',
        'delayed',
        'hold',
        'coverage',
        'version',
        'shared',
        'storage',
        'canonical',
        'empty',
    )
)


def purge_status(row):
    if not row.get('heartbeat'):
        return
    now = datetime.now(timezone.utc)
    deadline = row.get('delayed_readback_due')
    readback_deadline = deadline.timestamp() if deadline else 0
    if not deadline and row['mode'] == 'pilot' and (not row.get('readback') or row.get('delayed')):
        # Includes older receipts that counted outstanding checks without a deadline.
        readback_deadline = row['expires'].timestamp() + 300
    values = {k: row['totals'].get(k, 0) for k in _PURGE_TOTALS}
    values.update(
        remaining=row['remaining'],
        stopped=int(row['stopped']),
        heartbeat=row['heartbeat'].timestamp(),
        armed_at=row['armed_at'].timestamp(),
        stopped_at=row['stopped_at'].timestamp() if row.get('stopped_at') else 0,
        safety=int(row['reason'] in ('unknown', 'mismatch', 'fence', 'timeout')),
        failures=int(row['reason'] in ('failure_rate', 'execution')),
        lease_until=row['lease']['until'].timestamp() if row['lease'] else 0,
        readback_deadline=readback_deadline,
        readback_due=int(0 < readback_deadline <= now.timestamp()),
        oldest=(now - row['oldest']).total_seconds() if row['oldest'] else float('nan'),
        growth=row['growth'] if row['growth'] is not None else float('nan'),
    )
    for key, value in values.items():
        PURGE_CONTROL.labels(key).set(value)
