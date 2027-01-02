"""Pure v3 intent policy shared by projection, processing and on-open notes."""

from collections.abc import Mapping
import math
from datetime import datetime, timedelta, timezone

from config import historical_tier
from config.recorded_time_tolerances import CONTINUE_GAP_SECONDS
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.batch_pipeline import empty_transcription
from utils.conversations.fragment_visibility import BATCH_RECORD_OWNERS
from utils.conversations.v3 import OWNER_DELETED
from utils.conversations.v3.finish_stamp import FINISH_STAMP_FIELD
from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS, MIN_TASK_WORDS, text_word_count
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.summary_quality import content_units

# Listen seals a live v3 recording at a pause this long (config/conversations_v3.py rotation_seconds).
ROTATION_PAUSE_SECONDS = 1.5
LIVE_SUMMARY_FIELD = 'v3_live_summary'
LIVE_TITLE_STATE = 'v3_live_title_state'
EARLY_NAME = 'v3_early_name'
QUIET_SECONDS = 60
NAME_EXCLUSIONS = (
    'deleted',
    'is_deleted',
    OWNER_DELETED,
    'discarded',
    'is_locked',
    'backfilled',
    'imported',
    'sync_merged_into',
    'home_hidden',
    'hidden',
    'home_content_invalidated',
    'v3_audio_erased',
    'v3_recording_text_erased',
    'v3_text_erased',
    'v3_audio_purge_pending',
    'deleted_spans',
    'send_blocked_spans',
    'v3_silent_recovery',
)
NAME_SOURCE_FIELDS = [
    *NAME_EXCLUSIONS,
    'recording',
    'processing_tier',
    'pre_pairing_quarantined',
    'home_hidden_reason',
    'data_protection_level',
    'v3_manual_end',
    'v3_manual_end_requested',
    'v3_pending',
    'sync_content_revision',
    'v3_speech_landed_at',
]
# Reliability experiment end_open_conversation: True on a user-ended conversation the builder wrote from
# its End's live words alone (utils/conversations/v3/end_record.py), until its first stored speech lands.
END_RECORD = 'v3_end_record'
# With it: the instant of that End's last live word, kept until stored speech has reached it. The landing
# that reaches it owes the row one summary pass on the whole stored transcript (end_record.caught_up).
END_WORDS_UNTIL = 'v3_end_words_until'
# Only capture times from the bounded live tail. Remove them when every expected speech interval lands.
END_WORD_TIMES = 'v3_end_word_times'
# Stamped on a recording that rotation sealed: the listen hard cap in force, in seconds.
ROTATION_CAP_FIELD = 'v3_rotation_cap_seconds'
SETTLE_UNTIL_FIELD = 'v3_settle_until'
NATIVE_MANUAL_STOP = 'v3_native_manual_stop'
NATIVE_MANUAL_INPUT_REVISION = 'v3_native_manual_input_revision'
NATIVE_MANUAL_READY = 'v3_native_manual_ready_revision'
NATIVE_MANUAL_PROOF = 'v3_native_manual_ready_proof'
NATIVE_MANUAL_BINDING = 'v3_native_manual_binding'
NATIVE_MANUAL_NOTES_VISIBILITY = 'v3_native_manual_notes_visibility'
NATIVE_MANUAL_SETTLED = 'v3_native_manual_settled'
NATIVE_MANUAL_SOURCE_FIELDS = (
    NATIVE_MANUAL_STOP,
    NATIVE_MANUAL_READY,
    NATIVE_MANUAL_PROOF,
    'v3_manual_end',
    'finished_at',
    'finalization_job_id',
    'finalization_revision',
    'record_lane_owner',
    'record_upload_revision',
    'record_sealed_at',
    'record_audio_closed',
    'record_upload_sessions',
    'record_audio_partial',
    'record_upload_failed',
    'private_cloud_sync_enabled',
    'uses_custom_stt',
    'status',
    'discarded',
)
# How long a sealed recording's pending transcript keeps the previous stretch open.
TRANSCRIPT_WAIT = timedelta(minutes=15)
# How long an older device-sync stretch held while its speech settles (``outline._settle_older``, allowlisted owners)
# waits after the latest landing of its own sources: the next file of the talk can wait minutes for batch transcription
# (production 2026-12-01: 5 min 4 s). Only when the hold starts or ends moves; never its boundaries.
SETTLE_OLDER_SYNC_WINDOW = timedelta(minutes=10)


def settle_older_wait(lock_delay):
    """The wait after a held older sync stretch's latest landing: the sync window, never shorter than ``lock_delay``."""
    return max(lock_delay, SETTLE_OLDER_SYNC_WINDOW)


# Listen seals a recording for quiet no sooner than CONTINUE_GAP_SECONDS (the shortest conversation timeout)
# after its last speech. A seal sooner after the last line cut live speech, such as a socket reconnect, and the
# next capture from the same device opening that soon may carry the rest. 30 s of margin for the clocks.
LIVE_SEAL_GAP = timedelta(seconds=CONTINUE_GAP_SECONDS - 30)
# Clock slack, either way, where server capture clocks meet: a seal, the next socket's open, archived audio.
CAPTURE_SKEW = timedelta(seconds=10)
# How long a manual-end cut waits for the batch transcript of its own or a preceding sealed recording.
# Equal to the default lock delay: a Finish never settles later than the same speech would without one.
FINISH_WAIT = timedelta(minutes=5)


def outline_recovery_target(row):
    return (
        row.get('v3_derived')
        and row.get('status') == 'completed'
        and row.get('v3_process_failure_reason') == 'outline'
        and not is_pre_pairing_quarantined(row)
        and not any(row.get(key) for key in ('discarded', 'deleted', 'is_locked'))
    )


def needs_open_reconcile(row, *, promote_llm=False):
    return (
        row.get('v3_derived')
        and not is_pre_pairing_quarantined(row)
        and (
            row.get('status') == 'in_progress'
            or row.get('v3_unlocked')
            or (row.get('v3_process_failure_reason') == 'outline' and promote_llm)
        )
    )


def name_allowed(row):
    return (
        not historical_tier.is_historical(row)
        and not is_pre_pairing_quarantined(row)
        and row.get('data_protection_level') not in {'private', 'e2ee'}
        and not any(row.get(field) for field in NAME_EXCLUSIONS)
    )


def live_title_candidate(row):
    return (
        row.get('v3_derived') is True
        and name_allowed(row)
        and row.get('status') == 'in_progress'
        and row.get('tile_state') == 'live'
        and not row.get('recording')
        and not row.get('manual_end')
        and not row.get('title_locked')
        and not str(row.get('user_title') or '').strip()
        and (
            row.get(LIVE_TITLE_STATE) == 'published'
            or not str((row.get('structured') or {}).get('title') or '').strip()
        )
    )


def name_input(segments):
    """Count the projected words once per timed line, including unspaced scripts."""
    lines = {}
    for segment in segments:
        text = (segment.get('text') or '').strip()
        if text:
            key = (segment.get('start') or 0, segment.get('end') or 0, text)
            lines[key] = text
    transcript = '\n'.join(lines[k] for k in sorted(lines))
    return transcript, text_word_count(transcript)


def name_due(words, named, rewrites=True):
    """Name again once speech doubled since the last saved name, and grew by the word minimum.

    Every name reads the whole conversation, so naming on each small addition pays for it many times over.
    """
    return words - named >= max(MIN_TASK_WORDS, named) and (rewrites or not named)


def quiet_deadline(row):
    return math.ceil(row['finished_at'].timestamp()) + QUIET_SECONDS


def plan_name(row, recordings=None):
    """Keep the first wake across appends. Only its handler can move it later."""
    state = row.get(EARLY_NAME) or {}
    revision = row.get('sync_content_revision')
    if not live_title_candidate(row) or not revision or not isinstance(row.get('finished_at'), datetime):
        return
    covered = state.get('covered') == revision
    if not covered and (state.get('attempt') or [None])[0] == revision:
        return
    if not state.get('words') and name_input(row.get('transcript_segments') or [])[1] < MIN_TASK_WORDS:
        return
    state = state.copy()
    if not covered:
        state.setdefault('wake', [revision, max(quiet_deadline(row), state.get('after', 0) + 1)])
    if recordings is not None:
        # A pending source can be waiting for its close deadline. Compare the actual speech instead.
        state['sources'] = [
            (
                {k: recordings[rid].get(k) for k in ('sync_content_revision', 'v3_speech_landed_at')}
                if rid in recordings
                else None
            )
            for rid in row['v3_recording_ids']
        ]
    row[EARLY_NAME] = state


def closed_name(state):
    """A finished card keeps when its name was due and when it came. A wake that came due unanswered counts too."""
    kept = {k: v for k, v in state.items() if k in ('first_due', 'first_at')}
    if state.get('wake') and state['wake'][1] <= datetime.now(timezone.utc).timestamp():
        kept.setdefault('first_due', state['wake'][1])
    return kept


def live_summary_target(row):
    return (
        row.get('v3_derived') is True
        and row.get('status') == 'in_progress'
        and isinstance(row.get('started_at'), datetime)
        and isinstance(row.get('finished_at'), datetime)
        and row.get('data_protection_level') not in {'private', 'e2ee'}
        and not any(
            row.get(key)
            for key in ('recording', 'discarded', 'deleted', 'is_locked', 'home_hidden', 'sync_merged_into')
        )
    )


def field(row, name):
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def flag(row, name):
    """A v3 boolean marker is set only when it is literally True (never a truthy stand-in)."""
    return field(row, name) is True


def native_manual_binding(row, *, recording_id=None):
    """Bind manual notes to the same sealed upload and explicit stop that completed projection."""
    intent = row.get(NATIVE_MANUAL_STOP)
    upload_revision = row.get(NATIVE_MANUAL_READY)
    sealed_at = row.get('record_sealed_at')
    finished_at = row.get('finished_at')
    cid = recording_id or row.get('id')
    finalization_revision = row.get('finalization_revision')
    if (
        not isinstance(cid, str)
        or not cid
        or '/' in cid
        or not isinstance(intent, Mapping)
        or not finished_at
        or intent.get('finished_at') != finished_at
        or not intent.get('job_id')
        or intent.get('job_id') != row.get('finalization_job_id')
        or type(finalization_revision) is not int
        or finalization_revision < 1
        or intent.get('revision') != finalization_revision
        or type(upload_revision) is not int
        or upload_revision < 1
        or type(row.get('record_upload_revision')) is not int
        or row.get('record_upload_revision') != upload_revision
        or type(sealed_at) not in (int, float)
        or not math.isfinite(sealed_at)
        or sealed_at <= 0
        or row.get(NATIVE_MANUAL_PROOF) != {'seal': sealed_at, 'intent': intent}
        or row.get('recording') is not True
        or row.get('v3_manual_end') is not True
        or row.get('status') != 'completed'
        or row.get('record_lane_owner') != 'batch_live_v1'
        or row.get('record_audio_closed') is not True
        or row.get('private_cloud_sync_enabled') is not True
        or row.get('data_protection_level') not in {'standard', 'enhanced'}
        or any(
            row.get(key)
            for key in (
                'deleted',
                'discarded',
                'sync_merged_into',
                'is_locked',
                'uses_custom_stt',
                'record_upload_sessions',
                'record_upload_failed',
                'record_audio_partial',
            )
        )
    ):
        return None
    return {
        'recording_id': cid,
        'upload_revision': upload_revision,
        'sealed_at': sealed_at,
        'finished_at': finished_at,
        'finalization_revision': finalization_revision,
    }


def native_manual_notes_window(row, recording_id):
    """The exact derived window where validated native notes became visible."""
    if (
        not row.get('id')
        or not row.get('started_at')
        or not row.get('finished_at')
        or not recording_id
        or recording_id not in (row.get('v3_recording_ids') or [])
    ):
        return None
    return {
        'conversation_id': row['id'],
        'recording_id': recording_id,
        'started_at': row['started_at'],
        'finished_at': row['finished_at'],
    }


def native_manual_notes_receipt(row):
    """Call only alongside the notes write after the raw source passed its fence."""
    binding = row.get(NATIVE_MANUAL_BINDING)
    if (
        isinstance(binding, Mapping)
        and manual_intent(row)
        and row.get('home_hidden') is False
        and not any(row.get(key) for key in ('deleted', 'discarded', 'is_locked'))
    ):
        return native_manual_notes_window(row, binding.get('recording_id'))
    return None


def manual_intent(row):
    return bool(
        flag(row, 'v3_derived') and flag(row, 'manual_end') and field(row, 'kind') not in {'media', 'background'}
    )


def explicit_retry(row, trigger):
    return bool(flag(row, 'v3_derived') and trigger == ProcessingTrigger.USER_REPROCESS)


def full_notes(row, trigger=ProcessingTrigger.CAPTURE_END):
    return manual_intent(row) or explicit_retry(row, trigger)


def transcription_pending(row):
    """A partial-recording repair still has audio to transcribe.

    The partial marker stays on the recording after its coordinator settles, so its presence alone
    is not pending work. Runs number their generations from 1: nothing is planned yet at 0, and a
    planned generation is outstanding until it is applied.
    """
    mark = field(row, 'record_audio_partial')
    if not isinstance(mark, Mapping):
        return False
    generation = int(mark.get('generation') or 0)
    return generation == 0 or int(mark.get('applied_generation') or 0) < generation


def transcription_failed(row):
    # A partial/unproven tail is still recoverable; only explicit failure receipts close it.
    return bool(
        field(row, 'status') == 'failed'
        or field(row, 'record_upload_failed')
        or field(row, 'finalization_status') == 'dead_letter'
    )


def created_eligible(row):
    """A visible, completed, notes-bearing derived row owes one conversation-created delivery.

    Mirrors the legacy suppressions: discarded, locked, recordings, free-tier terminal minimums
    (terminal_no_derived_effects), historical-tier rows and silent backfill never fan out; hidden rows wait for
    visibility.
    """
    return bool(
        row
        and row.get('v3_derived')
        and row.get('v3_notes_written')
        # Notes written from live words alone (end_open_conversation, end_record) wait for the stored transcript.
        and not row.get(END_RECORD)
        and not row.get('recording')
        and not row.get('deleted')
        and not row.get('discarded')
        and not row.get('is_locked')
        and not row.get('home_hidden')
        # A conversation under the Home word minimum never fanned out; listed on Home
        # (CONVERSATIONS_V3_HOME_LIST_SHORT) it still does not.
        and row.get('home_hidden_reason') not in BELOW_MINIMUM_REASONS
        and not row.get('backfilled')
        and not row.get('terminal_no_derived_effects')
        and not is_pre_pairing_quarantined(row)
        and not historical_tier.is_historical(row)
        and row.get('data_protection_level') != 'private'
        and not row.get('v3_process_failed')
        and row.get('status') == 'completed'
        and not row.get('v3_quiet_repair')
        and not row.get('v3_created_delivered_at')
        and not row.get('v3_created_withheld')
    )


def confirmed_target_deleted(row, marker):
    """Both snapshots belong to this owner. Merge redirects can carry deletion flags too."""
    mark = marker.to_dict() or {}
    if any(
        doc.get('sync_merged_into') or doc.get('kept_by_merge') or doc.get('v3_claims_transferred_to')
        for doc in (row, mark)
    ):
        return False
    return row.get('deleted') is True or marker.exists


def builder_eligible(row):
    """A source recording the builder places into stretches (live and backfill passes alike)."""
    return bool(
        row
        and row.get('recording')
        and not row.get('deleted')
        and not row.get(OWNER_DELETED)
        and not row.get('discarded')
        and not row.get('sync_merged_into')
        and row.get('data_protection_level') != 'private'
        and row.get('started_at')
        and not row.get('_v3_unreadable')
        # A size-held recording none of whose lines a claim owns (conversations_v3.freeze_size_held) has nothing
        # to plan; left in, its emptied transcript would read as one that has not landed yet.
        and not (row.get('_v3_size_held') and not row.get('transcript_segments'))
    )


def awaiting_batch_transcript(row):
    """A sealed batch recording whose transcript has not landed: its audio may hold speech.

    The batch projection receipt (``record_projection_revision``) marks a landed transcript, empty or
    not; a provisional (fast-finish) transcript shows as segments. Failure receipts end the wait, and so
    does a recording closed without any audio (``empty_transcription.no_audio``).
    """
    return bool(
        flag(row, 'recording')
        and field(row, 'record_lane_owner') in BATCH_RECORD_OWNERS
        and field(row, 'status') in {'processing', 'completed'}
        and not field(row, 'record_projection_revision')
        and not field(row, 'transcript_segments')
        and not transcription_failed(row)
        and not empty_transcription.no_audio({key: field(row, key) for key in empty_transcription.NO_AUDIO_FIELDS})
        and not any(field(row, key) for key in ('deleted', 'discarded', 'sync_merged_into'))
        and field(row, 'data_protection_level') != 'private'
    )


def awaiting_transcript(row, now, cap_seconds):
    """A recording whose transcript has not landed yet: missing transcript is not silence.

    Bounded, so a stuck row cannot hold the previous stretch open: a live row that is past the
    rotation cap has heard no speech (it would have sealed), and a sealed row waits TRANSCRIPT_WAIT.
    """
    status = field(row, 'status')
    if status == 'processing':
        since = field(row, 'finished_at') or field(row, 'started_at')
        return since is not None and now - since < TRANSCRIPT_WAIT
    if status == 'in_progress':
        created = field(row, 'created_at') or field(row, 'started_at')
        return created is not None and now - created < timedelta(seconds=cap_seconds + 15)
    return False


def capture_clock(value):
    """A server capture stamp as an aware datetime: a datetime, or epoch seconds such as record_sealed_at."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if type(value) in (int, float) and math.isfinite(value) and value > 0:
        return datetime.fromtimestamp(value, timezone.utc)
    return None


def capture_closed_at(row):
    """When the server last closed a capture: its latest record seal, else its capture completion. Never
    finished_at, which is the last archived audio frame. A reseal moves it: right for a predecessor's cut."""
    return capture_clock(field(row, 'record_sealed_at')) or capture_clock(field(row, 'home_transcription_pending_at'))


def capture_first_closed_at(row):
    """When the server first closed a capture: the earliest of its first record seal (record_admitted_at), its
    capture completion and its latest seal. A reseal moves only the last, so a wait anchored here never restarts."""
    keys = ('record_admitted_at', 'home_transcription_pending_at', 'record_sealed_at')
    return min((at for at in (capture_clock(field(row, key)) for key in keys) if at is not None), default=None)


def finish_requested_at(row):
    """The trusted instant a Finish was requested on this capture (``v3_finish_requested.at``), or None."""
    stamp = field(row, FINISH_STAMP_FIELD)
    return capture_clock(stamp.get('at')) if isinstance(stamp, Mapping) else None


def explicitly_ended(row):
    """The user ended this capture (a requested or applied Finish): no later capture continues its predecessor."""
    return bool(flag(row, 'v3_manual_end_requested') or flag(row, 'v3_manual_end') or finish_requested_at(row))


def successor_hold_until(row, now, live_wait, landed):
    """Until when a successor capture keeps the stretch it may continue open, or None.

    Deadlines are absolute, on server stamps that do not move. The capture holds ``live_wait`` after it opened (a
    rotated row past its cap has heard no speech: it would have sealed). A first close inside that window then
    waits TRANSCRIPT_WAIT, never past both windows. A close after the window starts no wait, so an expired hold
    stays expired through a late close, a reseal or a retry. A Finish bounds every wait to FINISH_WAIT after its
    request. A failure receipt, a stamp in the future or a landed capture never holds; ``landed()`` is asked last,
    only of a closed capture, as it may read.
    """
    if transcription_failed(row):
        return None
    opened = capture_clock(field(row, 'created_at')) or capture_clock(field(row, 'started_at'))
    if opened is None or opened > now + CAPTURE_SKEW:
        return None
    window = opened + live_wait
    status = field(row, 'status')
    closed = capture_first_closed_at(row) if status in {'processing', 'completed'} else None
    if status == 'in_progress' or (status == 'processing' and closed is None):
        until = window  # capturing, or closing without a server close stamp yet
    elif closed is None or not opened - CAPTURE_SKEW <= closed <= min(window, now + CAPTURE_SKEW):
        return None
    else:
        until = min(closed + TRANSCRIPT_WAIT, window + TRANSCRIPT_WAIT)
    if explicitly_ended(row):
        requested = finish_requested_at(row) or closed or opened
        if requested > now + CAPTURE_SKEW:
            return None
        until = min(until, requested + FINISH_WAIT)
    if now >= until or (status != 'in_progress' and landed()):
        return None
    return until


def memory_eligible(row):
    """A derived row whose summary pass left memory extraction owed still takes it.

    The pass decided that memories are due for the content; this re-checks only what can change between
    that pass and the extraction (the same row states the summary pass itself refuses to process).
    """
    return bool(
        row
        and row.get('v3_derived')
        and not row.get('deleted')
        and not row.get('is_locked')
        and not row.get('discarded')
        and not row.get('v3_process_failed')
    )


def awaiting_end_transcript(row):
    """Check an End record whose transcript has already been decoded."""
    return bool(row.get(END_RECORD) and not content_units(row.get('transcript_segments')))


def processing_due(row, now):
    retry_at = row.get('v3_process_retry_after')
    return not isinstance(retry_at, datetime) or retry_at <= now


def outline_withheld(row):
    return is_pre_pairing_quarantined(row) or any(
        row.get(k)
        for k in (
            'deleted',
            'is_locked',
            'v3_audio_erased',
            'v3_audio_purge_pending',
            'v3_recording_text_erased',
            'v3_text_erased',
            'is_deleted',
            OWNER_DELETED,
            '_v3_unreadable',
        )
    )
