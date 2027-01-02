"""Closed reason vocabularies for metric labels, durable diagnostics and logs.

Contract (e) of the backend target architecture. Rules:

* Values are ``lower_snake``, at most 40 characters and content-free (no ids,
  no exception text).
* Every family has ``UNKNOWN = 'unknown'``.
* Class names end in ``Reason``, ``Stage`` or ``Outcome``.
* Metric labels take only enum members (see ``reason_label``) or a ``bounded_*``
  helper for builds and providers.

``reason_label`` never raises on a serving path. A non-member is counted in
``omi_reason_unknown_total{family}`` and returned as ``'unknown'``. The alert
(``omi:reason_unknown_ratio:rate30m{family}`` above 2% for 30 minutes) is
shipped by the Observability session's repo==live pipeline, not here.

This module must stay import-light: it is imported by ``utils.stt.live_reason``
and the batch-pipeline constants modules.
"""

from __future__ import annotations

import re
from enum import StrEnum

from database.reason_labels import (
    OMI_REASON_TOTAL as OMI_REASON_TOTAL,
    REASON_UNKNOWN_TOTAL as REASON_UNKNOWN_TOTAL,
    ReasonFamily as ReasonFamily,
    reason_label as _reason_label,
)

REASON_VALUE_MAX_LENGTH = 40


class CloudAdmissionReason(StrEnum):
    UNKNOWN = 'unknown'
    ADMITTED = 'admitted'
    UNENTITLED = 'plan_allowance_exhausted'
    INACTIVE = 'subscription_inactive'
    UNAVAILABLE = 'allowance_unavailable'
    INVALID_USAGE = 'usage_invalid'


class ServerBatchSuppressionReason(StrEnum):
    UNKNOWN = 'unknown'
    SUPPRESSED = 'suppressed'
    LANGUAGE_AUTO = 'language_auto'
    LANGUAGE_UNSUPPORTED = 'language_unsupported'
    PROFILE_MISMATCH = 'profile_mismatch'
    PRIVATE_SYNC_OFF = 'private_sync_off'
    CUSTOM_STT = 'custom_stt'
    MULTI_CHANNEL = 'multi_channel'
    PHONE_CALL = 'phone_call'
    ONBOARDING = 'onboarding'
    FIRST_RUN_VOICE = 'first_run_voice'
    PUSHER_UNAVAILABLE = 'pusher_unavailable'
    CAPTURE_NOT_OWNED = 'capture_not_owned'
    PLATFORM_UNSELECTED = 'platform_unselected'
    NOT_ENABLED = 'not_enabled'


class MemoryL1Reason(StrEnum):
    NOISE = 'noise'
    SHORT_OWNER_SPEECH = 'short_owner_speech'
    VOICE_WORK = 'voice_work'
    INACTIVE_OWNER = 'inactive_owner'
    UNKNOWN = 'unknown'


class MemoryGateReason(StrEnum):
    """Why an extracted memory candidate was dropped before persistence."""

    THIRD_PARTY = 'third_party'
    DUPLICATE = 'duplicate'
    SPEC = 'spec'
    UNCORROBORATED_IDENTITY = 'uncorroborated_identity'
    NON_OWNER_BIOGRAPHY = 'non_owner_biography'
    CLAIM_DUPLICATE = 'claim_duplicate'
    CLAIM_CONFLICT = 'claim_conflict'
    UNKNOWN = 'unknown'


class SmartMergeSkipReason(StrEnum):
    UNKNOWN = 'unknown'
    OFFER = 'removed_parts_offer'
    WRITE = 'removed_parts_write'


class CalendarLinkReason(StrEnum):
    """Why an overlapping calendar event was not linked to a conversation automatically."""

    AMBIENT = 'ambient'
    REMOTE_UNRELATED = 'remote_unrelated'
    UNKNOWN = 'unknown'


class HistoricalKeywordSearchOutcome(StrEnum):
    UNKNOWN = 'unknown'
    EMPTY = 'empty'
    NO_MATCH = 'no_match'
    MATCH = 'match'
    ERROR = 'error'


class NotesQualityRepairReason(StrEnum):
    UNKNOWN = 'unknown'
    CAPTURE_AVAILABILITY = 'capture_availability'
    EMPTY_HEADING = 'empty_heading'


class OwnerRecognitionProofReason(StrEnum):
    """Original-unit proof refusals; never identifiers or exception text."""

    UNKNOWN = 'unknown'
    NO_JOB = 'no_job'
    NO_RESULT = 'no_result'
    JOB_OWNER_MISMATCH = 'job_owner_mismatch'
    JOB_UNIT_MISMATCH = 'job_unit_mismatch'
    BINDING_OWNER_MISMATCH = 'binding_owner_mismatch'
    RECEIPT_MISSING = 'receipt_missing'
    ARTIFACT_ROW_MISSING = 'artifact_row_missing'
    ARTIFACT_CLEANED = 'artifact_cleaned'
    ARTIFACT_KIND_MISMATCH = 'artifact_kind_mismatch'
    ARTIFACT_OWNER_MISMATCH = 'artifact_owner_mismatch'
    ARTIFACT_UNIT_MISMATCH = 'artifact_unit_mismatch'
    GENERATION_MISMATCH = 'generation_mismatch'
    ERASURE = 'erasure'
    URI_MISMATCH = 'uri_mismatch'
    SKIPPED_EXPIRED = 'skipped_expired'
    SKIPPED_MERGED = 'skipped_merged'
    SKIPPED_SHARED_UNIT = 'skipped_shared_unit'
    PROJECTION_SEGMENT_MISSING = 'projection_segment_missing'
    PROJECTION_TEXT_MISMATCH = 'projection_text_mismatch'
    PROJECTION_POINT_WORDS = 'projection_point_words'
    PROJECTION_UNASSIGNED_WORDS = 'projection_unassigned_words'
    UNIT_PCM_FORMAT = 'unit_pcm_format'
    UNIT_DURATION = 'unit_duration'
    ENDPOINT_UNCONFIGURED = 'endpoint_unconfigured'
    PRIVATE_CLOUD_DISABLED = 'private_cloud_disabled'
    INVENTORY_PAIR_MISMATCH = 'inventory_pair_mismatch'
    INVENTORY_COUNT_MISMATCH = 'inventory_count_mismatch'
    DECODED_COVERAGE_HOLE = 'decoded_coverage_hole'
    DECODED_OVERLAP = 'decoded_overlap'
    DECODED_DURATION_MISMATCH = 'decoded_duration_mismatch'
    MANIFEST_UNVALIDATED = 'manifest_unvalidated'
    NO_PROVEN_WINDOW = 'no_proven_window'
    UNCOVERED_WINDOW = 'uncovered_window'
    GLOBAL_MANIFEST_AMBIGUITY = 'global_manifest_ambiguity'
    STALE_GENERATION = 'stale_generation'
    READ_BUDGET = 'read_budget'
    OTHER = 'other'


class OwnerRecognitionFinalPassOutcome(StrEnum):
    UNKNOWN = 'unknown'
    DISABLED = 'disabled'
    INELIGIBLE = 'ineligible'
    ADMITTED = 'admitted'
    DEPENDENCY_UNAVAILABLE = 'dependency_unavailable'


class OwnerRecognitionBatchEmbeddingOutcome(StrEnum):
    UNKNOWN = 'unknown'
    ATTEMPTED = 'attempted'
    SUCCESSFUL = 'successful'
    CACHED = 'cached'


class RecordSealRepairRunOutcome(StrEnum):
    """Terminal coordinator outcome, independent of individual row proof refusals."""

    UNKNOWN = 'unknown'
    COMPLETE = 'complete'
    INCOMPLETE = 'incomplete'


class RecordSealRepairRunStage(StrEnum):
    """Primary unfinished repair phase; overall also identifies a completed run."""

    UNKNOWN = 'unknown'
    PREPASS = 'prepass'
    SETUP = 'setup'
    DISCOVERY = 'discovery'
    ROWS = 'rows'
    CHECKPOINT = 'checkpoint'
    OVERALL = 'overall'


class PusherPcmStage(StrEnum):
    UNKNOWN = 'unknown'
    LIVE = 'live'
    TAIL = 'tail'


class RawPackExclusionReason(StrEnum):
    UNKNOWN = 'unknown'
    ARRIVAL_CLOCK = 'arrival_clock'
    DISABLED = 'disabled'
    BOUNDS = 'bounds'
    CHANNELS = 'channels'
    CODEC = 'codec'
    LAYOUT = 'layout'
    MISSING_MANIFEST = 'missing_manifest'
    AMBIGUOUS_MANIFEST = 'ambiguous_manifest'
    INVALID = 'invalid'


class PusherPcmErrorReason(StrEnum):
    UNKNOWN = 'unknown'
    ACQUIRE = 'acquire'
    RELEASE = 'release'
    LATE_STORAGE = 'late_storage'


class PusherTriggerAuthOutcome(StrEnum):
    """``omi_pusher_trigger_auth_total{outcome}``: one per trigger-stream handshake (SCA-8182)."""

    UNKNOWN = 'unknown'
    VERIFIED = 'verified'
    UNVERIFIED_NO_SECRET = 'unverified_no_secret'
    UNVERIFIED_NO_HEADER = 'unverified_no_header'
    REJECTED_MISMATCH = 'rejected_mismatch'
    REJECTED_NO_HEADER = 'rejected_no_header'
    REJECTED_NO_SECRET = 'rejected_no_secret'


class AppReviewConfigReason(StrEnum):
    UNKNOWN = 'unknown'
    CREDENTIALS_UNAVAILABLE = 'credentials_unavailable'
    STORE_API_ERROR = 'store_api_error'
    LIVE_HIDE_CLEARED = 'live_hide_cleared'
    SUBMISSION_TOKEN_UNAVAILABLE = 'submission_token_unavailable'
    SUBMISSION_TOKEN_REJECTED = 'submission_token_rejected'


class AppReviewConfigOutcome(StrEnum):
    UNKNOWN = 'unknown'
    OK = 'ok'
    PARTIAL = 'partial'
    ERROR = 'error'


class RecordGapFillOutcome(StrEnum):
    """One closed-record gap-fill attempt (``utils.batch_pipeline.record_gap_fill``)."""

    UNKNOWN = 'unknown'
    WRITTEN = 'written'
    SKIPPED_GATE = 'skipped_gate'
    SKIPPED_RECENT = 'skipped_recent'
    SKIPPED_MARKER = 'skipped_marker'
    SKIPPED_NO_PENDING = 'skipped_no_pending'
    SKIPPED_RETAINED = 'skipped_retained'
    SKIPPED_NO_GAP = 'skipped_no_gap'
    SKIPPED_NO_AUDIO = 'skipped_no_audio'
    SKIPPED_NOT_CONTIGUOUS = 'skipped_not_contiguous'
    SKIPPED_COLLISION = 'skipped_collision'
    SKIPPED_BUSY = 'skipped_busy'
    RACED = 'raced'
    FAILED = 'failed'


class RecordRetainedAckOutcome(StrEnum):
    """One option A byte-exact retained-copy proof (``utils.batch_pipeline.record_retained_ack``)."""

    UNKNOWN = 'unknown'
    ACKED = 'acked'
    SKIPPED_FILL = 'skipped_fill'
    SKIPPED_UNCOVERED = 'skipped_uncovered'
    SKIPPED_LOSSY_SOURCE = 'skipped_lossy_source'
    SKIPPED_BYTES_DIFFER = 'skipped_bytes_differ'
    SKIPPED_OUTSIDE_RECORD = 'skipped_outside_record'
    SKIPPED_BOUNDS = 'skipped_bounds'
    SKIPPED_PRIVACY = 'skipped_privacy'
    FAILED = 'failed'


class DeliveryOutcome(StrEnum):
    UNKNOWN = 'unknown'
    DELIVERED = 'delivered'
    NO_OP = 'no_op'
    DEFERRED = 'deferred'
    FAILED = 'failed'


class CaptureEndOutcome(StrEnum):
    UNKNOWN = 'unknown'
    STORED = 'stored'
    DUPLICATE = 'duplicate'
    STALE = 'stale'
    UNBOUND = 'unbound'
    DISABLED = 'disabled'
    INVALID = 'invalid'


class CaptureEndTypeReason(StrEnum):
    UNKNOWN = 'unknown'
    USER_INITIATED = 'user_initiated'
    SILENCE_BACKSTOP = 'silence_backstop'


class CaptureEndProofOutcome(StrEnum):
    UNKNOWN = 'unknown'
    PROVEN = 'proven'
    ABSENT = 'absent'
    PENDING = 'pending'
    CONTENT_BEHIND = 'content_behind'
    NO_SPEECH_CLOCK = 'no_speech_clock'
    RESUMED = 'resumed'
    CLOCK_UNKNOWN = 'clock_unknown'
    SEALED = 'sealed'
    SEALED_HELD = 'sealed_held'


class UploadTraceGateReason(StrEnum):
    UNKNOWN = 'unknown'
    NONE = 'none'
    RATE_LIMITED = 'rate_limited'
    AUTO_UPLOAD_OFF = 'auto_upload_off'
    BACKGROUND = 'background'
    RETRIES_EXHAUSTED = 'retries_exhausted'
    IN_FLIGHT = 'in_flight'
    OFFLINE = 'offline'
    SERVER_HOLD = 'server_hold'
    OTHER = 'other'


class ReturnedRecordingOutcome(StrEnum):
    UNKNOWN = 'unknown'
    NEW = 'new'
    REPEAT = 'repeat'


class SyncProcessingHoldOutcome(StrEnum):
    UNKNOWN = 'unknown'
    QUIET_WAIT = 'quiet_wait'
    WATERMARK_WAIT = 'watermark_wait'
    READY = 'ready'
    END_PROOF = 'end_proof'
    MAX_HOLD = 'max_hold'
    UNCHANGED = 'unchanged'
    IMMATERIAL = 'immaterial'
    LATE_CAP = 'late_cap'


class FutureCaptureRecoveryOutcome(StrEnum):
    UNKNOWN = 'unknown'
    ANCHORED = 'anchored'
    ANCHOR_PENDING = 'anchor_pending'
    IDENTITY_REQUIRED = 'identity_required'
    ANCHOR_ERROR = 'anchor_error'
    REFUSED = 'refused'


class FutureCaptureRequestOutcome(StrEnum):
    UNKNOWN = 'unknown'
    PREFLIGHT_REFUSED = 'preflight_refused'
    IDENTITY_REQUIRED = 'identity_required'
    ROUTE_DECLINED = 'route_declined'
    PRIOR_CUSTODY = 'prior_custody'
    DECODE_MEMO_HIT = 'decode_memo_hit'
    DECODE_FAILED = 'decode_failed'
    PRE_OFFSET_ERROR = 'pre_offset_error'
    REACHED_OFFSETS = 'reached_offsets'


class ListenSessionTranscriptOutcome(StrEnum):
    """One listen session's headline transcript outcome (``ListenSessionRuntime._session_transcript_outcome``)."""

    UNKNOWN = 'unknown'
    TRANSCRIBED = 'transcribed'
    NO_TRANSCRIPT = 'no_transcript'
    TOO_SHORT = 'too_short'


class PersonVoiceQualityReason(StrEnum):
    UNKNOWN = 'unknown'
    INVALID_PERSON_VOICEPRINT = 'invalid_person_voiceprint'
    INSUFFICIENT_PERSON_VOICE_AUDIO = 'insufficient_person_voice_audio'
    INCOMPATIBLE_PERSON_VOICEPRINT = 'incompatible_person_voiceprint'


class RecordingRotationOutcome(StrEnum):
    UNKNOWN = 'unknown'
    ROTATED = 'rotated'
    SAME_ROW = 'same_row'
    CREATE_FAILED = 'create_failed'
    SEAL_FAILED = 'seal_failed'
    SEAL_RETRY = 'seal_retry'
    HANDED_OFF = 'handed_off'
    OTHER_OWNER = 'other_owner'
    POINTER_FAILED = 'pointer_failed'
    SKIPPED_PRODUCER = 'skipped_producer'
    SUCCESSOR_KEPT = 'successor_kept'
    ATTEMPT_LIMIT = 'attempt_limit'


class StaleRecoveryOutcome(StrEnum):
    """Disposition of one reconnect stale-row finalization attempt."""

    UNKNOWN = 'unknown'
    ACCEPTED = 'accepted'
    NOT_ADMITTED = 'not_admitted'
    ERROR = 'error'
    OVERSIZED_CLOSE_ATTEMPTED = 'oversized_close_attempted'
    CURRENT_SESSION = 'current_session'
    CANCELLED = 'cancelled'


class DueMarkerSweepOutcome(StrEnum):
    """Result of re-marking one finalization job that had no due marker."""

    UNKNOWN = 'unknown'
    REMARKED = 'remarked'
    SKIPPED = 'skipped'
    ERROR = 'error'


class SummaryRepairDiscoveryOutcome(StrEnum):
    """Bounded counts for a summary repair discovery phase."""

    UNKNOWN = 'unknown'
    QUERIES = 'queries'
    QUERY_ERROR = 'query_error'
    FETCHED = 'fetched'
    EXAMINED = 'examined'
    UNEXAMINED = 'unexamined'
    ROW_REFUSED = 'row_refused'
    INVALID_PATH = 'invalid_path'
    ACCOUNT_DELETION_BLOCKED = 'account_deletion_blocked'
    EXPIRED = 'expired'
    OWNER_DEFERRED = 'owner_deferred'
    ATTEMPTED = 'attempted'
    ADMITTED = 'admitted'
    NOT_ADMITTED = 'not_admitted'
    REDRIVE_ERROR = 'redrive_error'


class RetryReason(StrEnum):
    UNKNOWN = 'unknown'
    LOCKED = 'locked'
    CALLBACK_PENDING = 'callback_pending'
    PERSISTENCE_FENCED = 'persistence_fenced'
    KILL_SWITCH_OFF = 'kill_switch_off'
    CUTOVER_STANDBY = 'cutover_standby'
    DEPENDENCY_WARMING = 'dependency_warming'
    POLICY_DEFER = 'policy_defer'


class ConsumerReason(StrEnum):
    UNKNOWN = 'unknown'
    PROCESSED = 'processed'
    NOT_DUE = 'not_due'
    PRIVACY_BLOCKED = 'privacy_blocked'
    TARGET_DELETED = 'target_deleted'
    SUPERSEDED = 'superseded'
    REDIRECTED = 'redirected'
    STALE_TOKEN = 'stale_token'
    LEASE_HELD = 'lease_held'
    EMPTY_OUTPUT_BLOCKED = 'empty_output_blocked'
    V3_CUSTODY_CONFLICT = 'v3_custody_conflict'
    SUMMARY_CLAIM_TOO_LARGE = 'summary_claim_too_large'
    TRANSCRIPT_UNREADABLE = 'transcript_unreadable'
    LATE_WORDS_OFF = 'late_words_off'


class LateNotesSkipReason(StrEnum):
    """Why an extra notes run for late words was not made."""

    UNKNOWN = 'unknown'
    LIMIT = 'limit'
    UNREADABLE = 'unreadable'
    EXPIRED = 'expired'


class RampReason(StrEnum):
    UNKNOWN = 'unknown'
    GATE_PASS = 'gate_pass'
    GATE_PENDING = 'gate_pending'
    GATE_FAIL = 'gate_fail'
    HOLD_INCOMPLETE = 'hold_incomplete'
    LOCKED_BY_OPERATOR = 'locked_by_operator'
    AT_CEILING = 'at_ceiling'
    DATA_LOSS = 'data_loss'
    PRIVACY = 'privacy'


class TransitionTailOutcome(StrEnum):
    """Disposition of a tiny cap-transition tail after its bounded grace."""

    UNKNOWN = 'unknown'
    COALESCED = 'coalesced'
    SEALED = 'sealed'


class HeldRecoverySkipOutcome(StrEnum):
    """Why a processing choice skipped a backlog item without any recovery attempt."""

    UNKNOWN = 'unknown'
    OUT_OF_SCOPE = 'out_of_scope'
    UNKNOWN_ORIGIN = 'unknown_origin'
    TEXT_OUT_OF_SCOPE = 'text_out_of_scope'
    # Intended: Free owners never recover (David, 2026-11-01). Kept out of the recovery gate.
    NOT_PAID = 'not_paid'


class HeldReplayRefusalReason(StrEnum):
    UNKNOWN = 'unknown'
    CLAIM = 'claim'
    CUT = 'cut'
    TRANSFERRED = 'transferred'
    ERASURE = 'erasure'


class HeldLiveGapOutcome(StrEnum):
    """Whether the live lane that owns a refused held file already stored the same minutes."""

    UNKNOWN = 'unknown'
    COVERED = 'covered'
    PARTLY = 'partly'
    # Under 20% of the file: nobody has these words.
    MISSING = 'missing'
    NOT_CLOSED = 'not_closed'
    GONE = 'gone'
    ON_HOLD = 'on_hold'
    # A partial or discarded recording, no stored-audio spans, or a failed read.
    UNPROVEN = 'unproven'


class TemporaryFileReason(StrEnum):
    """One attempt to protect or erase a chat voice message or an import archive that did not go the normal way."""

    UNKNOWN = 'unknown'
    # At upload.
    PROTECTED = 'protected'  # The owner is under a legal hold.
    UNVERIFIED = 'unverified'  # The hold could not be read: the file expires later instead.
    UNPROTECTED = 'unprotected'  # The protection failed or could not be confirmed.
    # The erase left the file.
    HOLD = 'hold'
    BUSY = 'busy'
    NO_OWNER = 'no_owner'
    NO_GENERATION = 'no_generation'
    OTHER = 'other'


class BacklogChoiceOutcome(StrEnum):
    """Result of a "Process waiting recordings" tap or a Stripe trial's one-time grant."""

    UNKNOWN = 'unknown'
    ACCEPTED = 'accepted'
    OUT_OF_SCOPE = 'out_of_scope'
    NOT_PAID = 'not_paid'
    CAPPED = 'capped'
    NOTHING_WAITING = 'nothing_waiting'
    STALE_INTENT = 'stale_intent'
    ERROR = 'error'


class StagingRetryOutcome(StrEnum):
    """Disposition of a held-audio staging attempt, including volatile custody."""

    UNKNOWN = 'unknown'
    RETRIED_OK = 'retried_ok'
    DEFERRED = 'deferred'
    EXHAUSTED = 'exhausted'
    PERMANENT = 'permanent'
    RETAINED = 'retained'


class SyncCaptureTimeReason(StrEnum):
    """Disposition of one sync upload capture time against the shared window.

    Owner: `utils/sync/capture_clock.py`. `accepted_future_skew` is a real
    capture whose phone clock runs ahead of the server within tolerance;
    `accepted_early_clamped` is a reset-clock stamp normalized to receipt time.
    `rejected_early` remains available when its kill switch is off;
    malformed stamps and beyond-tolerance future clocks stay refused.
    """

    UNKNOWN = 'unknown'
    ACCEPTED = 'accepted'
    ACCEPTED_FUTURE_SKEW = 'accepted_future_skew'
    ACCEPTED_EARLY_CLAMPED = 'accepted_early_clamped'
    REJECTED_FUTURE = 'rejected_future'
    REJECTED_EARLY = 'rejected_early'
    REJECTED_MALFORMED = 'rejected_malformed'


class ContainedDonorShadowOutcome(StrEnum):
    """`omi_sync_bridge_contained_donor_shadow_total{outcome}` for a processed sync donor.

    Owner: `utils/sync/bridge.py::_shadow_contained_donor`. The shadow count gates
    the shadow-to-on ramp, so the label is a closed enum rather than free text.
    `error` is a bounded read/compare failure: the shadow path still refuses.
    """

    UNKNOWN = 'unknown'
    WOULD_ABSORB = 'would_absorb'
    PARTIAL_OVERLAP = 'partial_overlap'
    OPEN_TARGET = 'open_target'
    NO_OVERLAP = 'no_overlap'
    NO_SEGMENT_SPAN = 'no_segment_span'
    UNPLACED_DONOR = 'unplaced_donor'
    DONOR_INELIGIBLE = 'donor_ineligible'
    ERROR = 'error'


class SyncBridgeTerminalOutcome(StrEnum):
    """`omi_sync_bridge_terminal_total{outcome}`: a lineage entry the bridge settled as terminal.

    Owner: `utils/sync/bridge.py::_record_bridge_source_terminal`. Every member is
    a donor that can never redirect at its survivor: the bridge leaves both rows
    untouched and stops replaying it instead of raising. `missing` and
    `not_tombstone` are the raw row defects; the rest come from
    `_bridge_source_defect` when chain repair is on.
    """

    UNKNOWN = 'unknown'
    MISSING = 'missing'
    NOT_TOMBSTONE = 'not_tombstone'
    REDIRECT_ELSEWHERE = 'redirect_elsewhere'
    CHAIN = 'chain'
    CHAIN_BROKEN = 'chain_broken'


class BatchIntakeOutcome(StrEnum):
    """`omi_batch_intake_outcome_total{outcome}`: where one v2 sync upload's batch routing landed.

    Owner: `utils/batch_pipeline/intake_outcome.py`. `batch` is an upload batch
    intake admitted fresh work. The legacy landing outcomes were deleted with
    legacy sync transcription (plan C C11). An upload following a prior durable
    owner carries no fresh decision and is not counted.
    """

    UNKNOWN = 'unknown'
    BATCH = 'batch'


class ProjectionTimingHoldReason(StrEnum):
    """Timing refusals recorded on batch projection quarantine receipts."""

    UNKNOWN = 'unknown'
    SEGMENT_OVER_CAP = 'segment_over_cap'
    TRANSCRIPT_CLOCK = 'transcript_clock'


class AdmissionHoldReason(StrEnum):
    """Closed reasons a compute-admission lease was held at defer time.

    Owner: `utils/batch_pipeline/admission.py`. The literals are that module's
    fair-use/ceiling/reservation/privacy/intake-missing holds; the spend-gate members mirror
    the refusal subset of `utils.observability.stt_cap_dispatch.DispatchReason`.
    Anything else folds to `unknown` by `reason_label`, never free text.
    """

    UNKNOWN = 'unknown'
    FAIR_USE_RESTRICTED = 'fair_use_restricted'
    DAILY_AUDIO_CEILING = 'daily_audio_ceiling'
    BACKFILL_RESERVATION = 'backfill_reservation'
    PRIVACY_BLOCKED = 'privacy_blocked'
    CONSENT_DENIED = 'consent_denied'
    ALLOWANCE_EXHAUSTED = 'allowance_exhausted'
    BUDGET_EXHAUSTED = 'budget_exhausted'
    ALLOWANCE_UNAVAILABLE = 'allowance_unavailable'
    ACCESS_DENIED = 'access_denied'
    SERVER_TEXT_OFF = 'server_text_off'
    # The upload intake is gone and the unit has no positive duration of its own: nothing can price it.
    INTAKE_MISSING = 'intake_missing'


class WorkOutcome(StrEnum):
    """`WorkResult.outcome` tokens (`utils/batch_pipeline/contracts.py`)."""

    UNKNOWN = 'unknown'
    SUCCESS = 'success'
    SILENCE = 'silence'
    NO_RECOVERABLE_SPEECH = 'no_recoverable_speech'


class BatchFinalPassOutcome(StrEnum):
    """Fallback outcomes of the batch whole-conversation pass (`utils/conversations/final_pass_batch.py`)."""

    UNKNOWN = 'unknown'
    SKIPPED_BUDGET = 'skipped_budget'
    SKIPPED_EXPIRED = 'skipped_expired'
    SKIPPED_MERGED = 'skipped_merged'
    SHARED_UNIT = 'skipped_shared_unit'
    REQUEUE = 'failed_requeue'
    SLOT_EXHAUSTED = 'skipped_slot_exhausted'
    RETRY_EXHAUSTED = 'skipped_retry_exhausted'
    FAILED_DEPENDENCY = 'failed_dependency'
    SKIPPED_NO_CHANGES = 'skipped_no_changes'
    TOO_LONG = 'failed_too_long'
    READ_BUDGET = 'failed_read_budget'
    INCOMPLETE_COVERAGE = 'failed_incomplete_coverage'
    PARTIAL_COVERAGE = 'partial_coverage'
    BATCH_AUDIO = 'failed_batch_audio'
    INCOMPATIBLE_SPACE = 'failed_incompatible_space'
    REVOKED = 'failed_revoked'
    UNASSIGNED_WORDS = 'failed_unassigned_words'


class QuarantineReason(StrEnum):
    """`quarantine_reason` stored on a batch job. `worker_failed` is the only writer today."""

    UNKNOWN = 'unknown'
    WORKER_FAILED = 'worker_failed'


class RefactorShadowOutcome(StrEnum):
    """Shared capture/speaker/lifecycle comparison vocabulary."""

    UNKNOWN = 'unknown'
    AGREE = 'agree'
    DISAGREE = 'disagree'
    ERROR = 'error'


class CaptureCoverageOutcome(StrEnum):
    """Exact frame admission and skipped-seconds dispositions."""

    UNKNOWN = 'unknown'
    COVERED = 'covered'
    PARTIAL = 'partial'
    UNCOVERED = 'uncovered'
    SKIPPED = 'skipped'
    WOULD_SKIP = 'would_skip'


class MonthlyUsageShadowOutcome(StrEnum):
    """Closed outcomes for the monthly usage snapshot comparison."""

    UNKNOWN = 'unknown'
    MATCH = 'match'
    MISMATCH = 'mismatch'
    RACE = 'race'
    SKIPPED = 'skipped'
    ERROR = 'error'


class SyncPlaybackAudioFilesOutcome(StrEnum):
    """``omi_sync_playback_audio_files_total{outcome}``: one per batch sync upload projecting its chunks."""

    UNKNOWN = 'unknown'
    APPLIED = 'applied'
    UNCHANGED = 'unchanged'
    DEFERRED = 'deferred'
    HELD = 'held'
    GONE = 'gone'
    NO_CHUNKS = 'no_chunks'
    TOO_LARGE = 'too_large'
    ERROR = 'error'


class ShadowParityOutcome(StrEnum):
    """`omi_jobstore_shadow_parity_total{outcome}` (lane 12, Postgres shadow-write parity)."""

    UNKNOWN = 'unknown'
    MATCH = 'match'
    MISMATCH = 'mismatch'
    MISSING = 'missing'
    EXTRA = 'extra'
    UNCOMPARABLE = 'uncomparable'
    MIRRORED = 'mirrored'
    ERROR = 'error'
    TIMEOUT = 'timeout'
    DROPPED = 'dropped'
    SKIPPED = 'skipped'


class ShadowConvergenceOutcome(StrEnum):
    """`omi_jobstore_shadow_convergence_total{outcome}` (lane 12, A2 gate: mirror lag vs divergence)."""

    UNKNOWN = 'unknown'
    CONVERGED = 'converged'
    DIVERGED = 'diverged'
    DROPPED = 'dropped'
    ERROR = 'error'


class ProviderSttReason(StrEnum):
    """Lane 8 owns the member list; the base set is the pre-recorded provider-STT stage vocabulary."""

    UNKNOWN = 'unknown'
    NONE = 'none'
    BYOK = 'byok'
    UNSUPPORTED_LANGUAGE = 'unsupported_language'
    PROVIDER_FAILED = 'provider_failed'


# All-vendor batch routing (utils/batch_pipeline/vendor_route_contracts.py). Slice A froze
# these member lists; a slice that needs a new value posts the change before adding it.


class VendorRouteReason(StrEnum):
    """Why selection chose a route: ``omi_batch_pipeline_vendor_route_decisions_total{route,reason}``."""

    UNKNOWN = 'unknown'
    CHEAPEST = 'cheapest'
    ORDERED = 'ordered'
    GPU_FLOOR = 'gpu_floor'
    SOLE_CAPABLE = 'sole_capable'
    FAILOVER = 'failover'
    NO_HEALTHY_ROUTE = 'no_healthy_route'
    GPU_OVERFLOW = 'gpu_overflow'
    KILL_SWITCH = 'kill_switch'
    NOT_IN_COHORT = 'not_in_cohort'


class VendorRouteTableOutcome(StrEnum):
    """Which rung of the table ladder served: ``..._vendor_route_table_loads_total{outcome}``."""

    UNKNOWN = 'unknown'
    CONFIGURED = 'configured'
    LAST_VALID = 'last_valid'
    BUILTIN = 'builtin'


class VendorHealthReason(StrEnum):
    """Second element of ``VendorHealth.allows(service)``."""

    UNKNOWN = 'unknown'
    HEALTHY = 'healthy'
    HALF_OPEN_PROBE = 'half_open_probe'
    DEGRADED = 'degraded'
    BREAKER_OPEN = 'breaker_open'
    FUNDS_REFUSAL = 'funds_refusal'
    RATE_LIMITED = 'rate_limited'
    DAILY_CAP_REACHED = 'daily_cap_reached'
    MONTHLY_BUDGET_REACHED = 'monthly_budget_reached'
    NOT_ADMITTED = 'not_admitted'
    STATE_UNAVAILABLE = 'state_unavailable'


class VendorAttemptOutcome(StrEnum):
    """One vendor attempt's outcome: ``..._vendor_attempts_total{provider,outcome}``."""

    UNKNOWN = 'unknown'
    RUNNING = 'running'
    OK = 'ok'
    SILENCE = 'silence'
    ERROR_5XX = 'error_5xx'
    TIMEOUT = 'timeout'
    RATE_LIMITED = 'rate_limited'
    CREDIT_REFUSAL = 'credit_refusal'
    EMPTY_VALIDATED = 'empty_validated'
    INVALID_RESPONSE = 'invalid_response'
    ABANDONED = 'abandoned'
    SUPERSEDED = 'superseded'
    # Slice D (bus ask fe314f): our own failure on the attempt (invalid audio before the POST, an
    # invalid payload or unexpected local error after it). Billable, never fails over.
    LOCAL_FAILURE = 'local_failure'


class VendorHoldReason(StrEnum):
    """Why a unit is parked in ``vendor_held``: ``..._vendor_held_units{reason}``."""

    UNKNOWN = 'unknown'
    NO_HEALTHY_VENDOR = 'no_healthy_vendor'
    FUNDS_REFUSAL = 'funds_refusal'
    CAP_REACHED = 'cap_reached'
    RATE_LIMITED = 'rate_limited'
    HEALTH_UNAVAILABLE = 'health_unavailable'


class VendorHoldOutcome(StrEnum):
    """``..._vendor_held_transitions_total{outcome}``."""

    UNKNOWN = 'unknown'
    HELD = 'held'
    REDRIVEN = 'redriven'
    REROUTED_GPU = 'rerouted_gpu'
    RELEASED = 'released'


class DispatchRefusalReason(StrEnum):
    """Why no byte of a unit's audio may be sent to a vendor (``..._vendor_dispatch_blocked_total{outcome}``).

    ``deleted`` is final for the unit; the others wait and check again. The Go sender uses the same values.
    """

    UNKNOWN = 'unknown'
    DELETED = 'deleted'
    SPAN_OVERLAP = 'span_overlap'
    SPAN_UNKNOWN = 'span_unknown'
    UNAVAILABLE = 'unavailable'


class LiveSttReason(StrEnum):
    """Live STT failover and health reasons (1:1 with the legacy LIVE_STT_REASONS frozenset)."""

    UNKNOWN = 'unknown'
    INITIALIZATION_FAILED = 'initialization_failed'
    CONNECTION_LOST = 'connection_lost'
    SEND_FAILED = 'send_failed'
    SOCKET_UNAVAILABLE = 'socket_unavailable'
    MODULATE_SERVE_ERROR = 'modulate_serve_error'
    PROVIDER_BUDGET_EXHAUSTED = 'provider_budget_exhausted'
    PROVIDER_AUTH_REJECTED = 'provider_auth_rejected'
    PROVIDER_RATE_LIMITED = 'provider_rate_limited'
    PROVIDER_429 = 'provider_429'
    PROVIDER_5XX = 'provider_5xx'
    TIMEOUT = 'timeout'
    SONIOX_IDLE_TIMEOUT = 'soniox_idle_timeout'
    SONIOX_REQUEST_TIMEOUT = 'soniox_request_timeout'
    SONIOX_NO_AUDIO_TEARDOWN = 'soniox_no_audio_teardown'
    SONIOX_ROTATION = 'soniox_rotation'
    CAPACITY_FULL = 'capacity_full'
    SEND_QUEUE_FULL = 'send_queue_full'
    REPLAY_SEND_STALLED = 'replay_send_stalled'
    DELIVERY_EXPIRED = 'delivery_expired'
    # The session's capture replay ring outgrew its horizon before the leg emitted;
    # session-local, never provider capacity or failure.
    REPLAY_RING_OVERFLOW = 'replay_ring_overflow'
    ALLOCATION_REJECTED = 'allocation_rejected'
    CAPABILITY_MISMATCH = 'capability_mismatch'
    FIRST_TEXT_DEADLINE = 'first_text_deadline'
    NO_TEXT_RESCUE_COMPLETE = 'no_text_rescue_complete'
    EMPTY_STREAK = 'empty_streak'
    SONIOX_INVALID_HINT = 'soniox_invalid_hint'
    VAD_FAILED = 'vad_failed'
    CLIENT_DISCONNECT = 'client_disconnect'
    NORMAL_CLOSE = 'normal_close'
    CANCELLED = 'cancelled'
    OTHER = 'other'
    CONFIG_INCOMPLETE = 'config_incomplete'
    AUTH = 'auth'
    QUOTA = 'quota'
    TEXT = 'text'
    NO_TEXT = 'no_text'


class LocalPreviewEngineUnavailableReason(StrEnum):
    """LivePreviewReason failure wire values; unknown client input folds to OTHER."""

    UNKNOWN = 'unknown'
    OS_TOO_OLD = 'os_too_old'
    OS_ENGINE_UNAVAILABLE = 'os_engine_unavailable'
    LOCALE_UNSUPPORTED = 'locale_unsupported'
    LOCALE_ASSET_MISSING = 'locale_asset_missing'
    SPEECH_PERMISSION_DENIED = 'speech_permission_denied'
    BUNDLED_NOT_INSTALLED = 'bundled_not_installed'
    BUNDLED_NOT_BUILT = 'bundled_not_built'
    ENGINE_ERROR = 'engine_error'
    OTHER = 'other'


class LocalPreviewOutcome(StrEnum):
    """Mobile local-preview lane admission at listen session start (routers/listen/local_preview.py)."""

    UNKNOWN = 'unknown'
    ADMITTED = 'admitted'
    NOT_REQUESTED = 'not_requested'
    KILL_SWITCH = 'kill_switch'
    CUSTOM_STT = 'custom_stt'
    MULTI_CHANNEL = 'multi_channel'
    ONBOARDING = 'onboarding'
    FIRST_RUN_VOICE = 'first_run_voice'
    PHONE_CALL = 'phone_call'
    PRIVATE_SYNC_OFF = 'private_sync_off'
    NOT_BATCH_LANE = 'not_batch_lane'
    POLICY_ERROR = 'policy_error'


class PreviewCustodyFallbackReason(StrEnum):
    """Why a local-preview custody promotion opened a live transport instead (routers/listen/preview_custody.py)."""

    UNKNOWN = 'unknown'
    NONE = 'none'
    POLICY = 'policy'
    ARCHIVE = 'archive'
    CLAIM = 'claim'


class ServiceWindowOutcome(StrEnum):
    """Disposition of one admitted service-VIP window POST (`utils/stt/window_replicas.py`)."""

    UNKNOWN = 'unknown'
    ERROR = 'service_error'
    QUEUE_TIMEOUT = 'service_queue_timeout'
    TEXT = 'service_text'
    EMPTY = 'service_empty'
    CANCELLED = 'service_cancelled'


class WorkerValidationStage(StrEnum):
    """Worker validation stage tokens."""

    UNKNOWN = 'unknown'
    FETCH_DECODE = 'fetch_decode'
    VAD_WINDOWS = 'vad_windows'
    WORD_CLOCKS = 'word_clocks'
    ASSEMBLE_WORDS = 'assemble_words'
    ASR_RECOVERY = 'asr_recovery'


class WorkerValidationReason(StrEnum):
    """Worker validation failure reasons."""

    UNKNOWN = 'unknown'
    STAGED_AUDIO_INVALID = 'staged_audio_invalid'
    WORD_SHAPE = 'word_shape'
    WORD_CLOCK = 'word_clock'
    WORD_SEQUENCE = 'word_sequence'
    VAD_NONFINITE = 'vad_nonfinite'
    VAD_ORDER = 'vad_order'
    VAD_BOUNDS = 'vad_bounds'
    EMPTY_ASR = 'empty_asr'
    NO_OWNED_WORDS = 'no_owned_words'
    UNSUPPORTED_LANGUAGE = 'unsupported_language'


class FetchDecodeFailureReason(StrEnum):
    """Fetch/decode failure reasons classified for batch_worker_failed."""

    UNKNOWN = 'unknown'
    STAGED_AUDIO_INVALID = 'staged_audio_invalid'
    RETAINED_PCM_DIGEST_CHANGED = 'retained_pcm_digest_changed'
    RETAINED_PCM_LENGTH_MISMATCH = 'retained_pcm_length_mismatch'
    RETAINED_CAPTURE_CHECKSUM_MISMATCH = 'retained_capture_checksum_mismatch'
    RETAINED_AUDIO_SIZE_INVALID = 'retained_audio_size_invalid'
    ENCRYPTED_AUDIO_TRUNCATED = 'encrypted_audio_truncated'
    ENCRYPTED_AUDIO_FRAME_INVALID = 'encrypted_audio_frame_invalid'
    RETAINED_PCM_INVALID = 'retained_pcm_invalid'
    RETAINED_SOURCE_BUCKET_REJECTED = 'retained_source_bucket_rejected'
    RETAINED_SOURCE_SIZE_BUDGET = 'retained_source_size_budget'
    INVALID_RETAINED_MANIFEST = 'invalid_retained_manifest'
    WAL_PACKET_INVALID = 'wal_packet_invalid'
    CAPTURE_DECODE_INVALID = 'capture_decode_invalid'
    OPUS_STREAM_TRUNCATED = 'opus_stream_truncated'
    OPUS_PACKET_INVALID = 'opus_packet_invalid'
    STAGED_ARTIFACT_SIZE_INVALID = 'staged_artifact_size_invalid'
    STAGED_ARTIFACT_ENVELOPE_INVALID = 'staged_artifact_envelope_invalid'
    STAGED_ARTIFACT_REFERENCE_INVALID = 'staged_artifact_reference_invalid'
    RETAINED_CONVERSATION_MISSING = 'retained_conversation_missing'
    DECODED_DURATION_MISMATCH = 'decoded_duration_mismatch'
    UNCLASSIFIED = 'unclassified'


class RecoveryFailureStage(StrEnum):
    """Recovery failure stage tokens."""

    UNKNOWN = 'unknown'
    AUDIO_VALIDATION = 'audio_validation'
    STRICT_VAD = 'strict_vad'
    PROVIDER = 'provider'
    RESPONSE_VALIDATION = 'response_validation'
    PAYLOAD_VALIDATION = 'payload_validation'


class RecoveryFailureReason(StrEnum):
    """Recovery failure reasons."""

    UNKNOWN = 'unknown'
    INVALID_AUDIO = 'invalid_audio'
    VAD_FAILED = 'vad_failed'
    INVALID_VAD = 'invalid_vad'
    NO_SPEECH = 'no_speech'
    PROVIDER_FAILED = 'provider_failed'
    INVALID_RESPONSE = 'invalid_response'
    EMPTY_ASR = 'empty_asr'
    INVALID_PAYLOAD = 'invalid_payload'
    OPERATION_FAILED = 'operation_failed'
    ABANDONED_RUNNING = 'abandoned_running'


class FlexFirstOutcome(StrEnum):
    UNKNOWN = 'unknown'
    ATTEMPT = 'attempt'
    FLEX = 'flex'
    UNCONFIRMED_TIER = 'unconfirmed_tier'
    STOPPED_AFTER_ERROR = 'stopped_after_error'
    FALLBACK_STANDARD = 'fallback_standard'


class ConvStructureFlexFallbackReason(StrEnum):
    """Why a request fell back from Flex to Standard."""

    UNKNOWN = 'unknown'
    TIMEOUT = 'timeout'
    HTTP_429 = 'http_429'
    OTHER = 'other'


class FlexSkipReason(StrEnum):
    """Why a call on a Flex-eligible lane was billed at the Standard tier (utils.llm.flex_skip)."""

    UNKNOWN = 'unknown'
    SINGLE_DISPATCH = 'single_dispatch'
    WAITED = 'waited'
    REQUEST_DEADLINE = 'request_deadline'
    PASS_BUDGET_LOW = 'pass_budget_low'
    ADMISSION_GATE = 'admission_gate'
    FLEX_429 = 'flex_429'
    FLEX_TIMEOUT = 'flex_timeout'
    TOOL_TURN = 'tool_turn'


class FallbackReason(StrEnum):
    """Every reason `record_fallback` may emit (superset of LiveSttReason)."""

    UNKNOWN = 'unknown'
    INPUT_MISSING = 'input_missing'
    RETAINED_DIGEST_CHANGED = 'retained_digest_changed'
    REVISION_CHANGED = 'revision_changed'
    INITIALIZATION_FAILED = 'initialization_failed'
    CONNECTION_LOST = 'connection_lost'
    SEND_FAILED = 'send_failed'
    SOCKET_UNAVAILABLE = 'socket_unavailable'
    MODULATE_SERVE_ERROR = 'modulate_serve_error'
    PROVIDER_BUDGET_EXHAUSTED = 'provider_budget_exhausted'
    PROVIDER_ROUTE_EXCLUDED = 'provider_route_excluded'
    PROVIDER_AUTH_REJECTED = 'provider_auth_rejected'
    PROVIDER_RATE_LIMITED = 'provider_rate_limited'
    PROVIDER_429 = 'provider_429'
    PROVIDER_5XX = 'provider_5xx'
    TIMEOUT = 'timeout'
    SONIOX_IDLE_TIMEOUT = 'soniox_idle_timeout'
    SONIOX_REQUEST_TIMEOUT = 'soniox_request_timeout'
    SONIOX_NO_AUDIO_TEARDOWN = 'soniox_no_audio_teardown'
    SONIOX_ROTATION = 'soniox_rotation'
    CAPACITY_FULL = 'capacity_full'
    SEND_QUEUE_FULL = 'send_queue_full'
    REPLAY_SEND_STALLED = 'replay_send_stalled'
    DELIVERY_EXPIRED = 'delivery_expired'
    REPLAY_RING_OVERFLOW = 'replay_ring_overflow'
    ALLOCATION_REJECTED = 'allocation_rejected'
    CAPABILITY_MISMATCH = 'capability_mismatch'
    FIRST_TEXT_DEADLINE = 'first_text_deadline'
    NO_TEXT_RESCUE_COMPLETE = 'no_text_rescue_complete'
    EMPTY_STREAK = 'empty_streak'
    SONIOX_INVALID_HINT = 'soniox_invalid_hint'
    VAD_FAILED = 'vad_failed'
    CLIENT_DISCONNECT = 'client_disconnect'
    NORMAL_CLOSE = 'normal_close'
    CANCELLED = 'cancelled'
    OTHER = 'other'
    CONFIG_INCOMPLETE = 'config_incomplete'
    AUTH = 'auth'
    QUOTA = 'quota'
    TEXT = 'text'
    NO_TEXT = 'no_text'
    GATE_UNAVAILABLE = 'gate_unavailable'
    USAGE_ROOT_MISSING = 'usage_root_missing'
    USAGE_FENCE_BLOCKED = 'usage_fence_blocked'
    HTTP_ERROR = 'http_error'
    HTTP_429 = 'http_429'
    TRANSPORT_ERROR = 'transport_error'
    UNAVAILABLE = 'unavailable'
    UNCONFIGURED = 'unconfigured'
    MALFORMED = 'malformed'
    ENQUEUE_FAILED = 'enqueue_failed'
    CIRCUIT_OPEN = 'circuit_open'
    LAST_RESORT = 'last_resort'
    LOCAL_HEAL = 'local_heal'
    POLICY = 'policy'
    DISPATCH_DISABLED = 'dispatch_disabled'
    BYOK = 'byok'
    # main #22734/#22647 (sync 10)
    SESSION_EXCLUDED = 'session_excluded'
    RECOVERY_BUDGET = 'recovery_budget'
    MALFORMED_DOC = 'malformed_doc'
    AUTH_ERROR = 'auth_error'
    CONNECTION_ERROR = 'connection_error'
    PRIVATE_TOOL_OUTPUT_IN_CONTEXT = 'private_tool_output_in_context'
    NOT_AUTHORIZED = 'not_authorized'
    AUTHORIZATION_UNAVAILABLE = 'authorization_unavailable'
    UNMIGRATED_PRINCIPAL = 'unmigrated_principal'
    DOCUMENT_SIZE_LIMIT = 'document_size_limit'
    TRANSCRIPT_UNREADABLE = 'transcript_unreadable'
    KEPT_OVER_80PCT = 'kept_over_80pct'
    NONE = 'none'
    DEFERRALS_EXHAUSTED = 'deferrals_exhausted'
    PRE_LOCK_EXPIRY = 'pre_lock_expiry'
    MARKER_CLEAR_FAILED = 'marker_clear_failed'
    MARKER_FAILED = 'marker_failed'
    OWNER_WRITE_FAILED = 'owner_write_failed'
    ENQUEUE_UNCERTAIN = 'enqueue_uncertain'
    ACQUIRE_UNSETTLED = 'acquire_unsettled'
    MARKER_TIMEOUT = 'marker_timeout'
    PREAMBLE_TIMEOUT = 'preamble_timeout'
    STORE_CREDENTIALS_UNAVAILABLE = 'store_credentials_unavailable'
    STORE_API_ERROR = 'store_api_error'
    # A bounded lookup stopped at its read cap before it could prove absence (v3 holdout /live).
    LOOKUP_CAP = 'lookup_cap'
    # One pending recording's own closure is over a v3 closure budget on every pass (#27655).
    CLOSURE_BUDGET = 'closure_budget'
    # One pending recording's own new window keeps planning an id its owner deleted (#27655).
    DELETED_TARGET = 'deleted_target'


class NotesAgentForceReason(StrEnum):
    """Why an agentic notes run was given a system-directed submit turn (first reason only)."""

    UNKNOWN = 'unknown'
    LOOKUP_CAP = 'lookup_cap'
    SUBMISSION_REJECTED_AT_CAP = 'submission_rejected_at_cap'
    SUBMISSION_REJECTED = 'submission_rejected'
    TEXT_ONLY_RESPONSE = 'text_only_response'
    PRIOR_REJECTION = 'prior_rejection'
    TURN_LIMIT = 'turn_limit'
    COST_LIMIT = 'cost_limit'
    DEADLINE = 'deadline'


class NotesAgentTransportReason(StrEnum):
    """Why a notes run could not use the managed tool transport."""

    UNKNOWN = 'unknown'
    MISSING_OWNER = 'missing_owner'
    BYOK = 'byok'
    UNSUPPORTED_MODEL = 'unsupported_model'


def reason_values(enum: type[StrEnum]) -> frozenset[str]:
    """The enum's members as plain strings, excluding ``unknown`` (legacy frozenset shape)."""
    return frozenset(member.value for member in enum if member.value != 'unknown')


def reason_label(family: ReasonFamily, value: object, enum: type[StrEnum]) -> str:
    """Normalize and count through the single shared reason telemetry core."""
    return _reason_label(family, value, enum)


class AllowanceGraceOutcome(StrEnum):
    """``omi_batch_allowance_auto_grace_total{outcome}``: one per owner check that reached a grace decision."""

    UNKNOWN = 'unknown'
    GRANTED = 'granted'
    DEFERRED = 'deferred'
    FAILED = 'failed'


class BatchCleanupRowOutcome(StrEnum):
    """``omi_batch_pipeline_cleanup_rows_total{outcome}``: one per due artifact receipt cleanup handled (SCA-8001)."""

    UNKNOWN = 'unknown'
    DELETED = 'deleted'
    KEPT = 'kept'
    HELD = 'held'
    PARKED = 'parked'
    DEFERRED = 'deferred'
    RETRY = 'retry'
    OVERFLOW = 'overflow'
    LATE = 'late'
    WAITING = 'waiting'


class BatchCleanupObjectOutcome(StrEnum):
    """``omi_batch_pipeline_cleanup_objects_total{outcome}``: one per object delete cleanup attempted (SCA-8001)."""

    UNKNOWN = 'unknown'
    DELETED = 'deleted'
    GONE = 'gone'
    FAILED = 'failed'


class SuperwallRevenueOutcome(StrEnum):
    """``omi_superwall_revenue_events_total{outcome}``: what became of a custom store event of a
    Superwall-sold Stripe subscription (utils/superwall_revenue.py)."""

    UNKNOWN = 'unknown'
    # Sent: Superwall's answer per event.
    ACCEPTED = 'accepted'
    REJECTED = 'rejected'
    # A first report left to its Cloud Task, or sent at once because the task could not be scheduled.
    HELD = 'held'
    HOLD_UNAVAILABLE = 'hold_unavailable'
    # Not sent.
    SEND_FAILED = 'send_failed'
    STRIPE_READ_FAILED = 'stripe_read_failed'
    REPORT_ERROR = 'report_error'
    # A marked event that builds no custom store event, and why.
    NOT_REPORTED = 'not_reported'
    UNMARKED = 'unmarked'
    MISSING_UID = 'missing_uid'
    UNKNOWN_PLAN = 'unknown_plan'
    PARTIAL_REFUND = 'partial_refund'
    REFUND_NOT_CURRENT_PERIOD = 'refund_not_current_period'
    UNSUPPORTED_INVOICE = 'unsupported_invoice'
    CONTEXT_MISSING = 'context_missing'
    MALFORMED = 'malformed'


class SummaryAutoRetryOutcome(StrEnum):
    """``omi_summary_auto_retry_total{outcome}``: one per automatic summary retry sweep row (SCA-6950)."""

    UNKNOWN = 'unknown'
    CLAIMED = 'claimed'
    SUCCEEDED = 'succeeded'
    FAILED = 'failed'
    CAPPED_GLOBAL = 'capped_global'
    CAPPED_OWNER = 'capped_owner'
    DEFERRED_BUSY = 'deferred_busy'
    DEFERRED_CHANGED = 'deferred_changed'
    SKIPPED_ACCOUNT = 'skipped_account'
    SKIPPED_AGED = 'skipped_aged'
    SKIPPED_ALREADY_ATTEMPTED = 'skipped_already_attempted'
    SKIPPED_BYOK = 'skipped_byok'
    SKIPPED_CLAIM_REJECTED = 'skipped_claim_rejected'
    SKIPPED_HISTORICAL = 'skipped_historical'
    SKIPPED_MISSING = 'skipped_missing'
    SKIPPED_NO_SPEECH = 'skipped_no_speech'
    SKIPPED_NOT_DUE = 'skipped_not_due'
    SKIPPED_NOT_OWNED = 'skipped_not_owned'
    SKIPPED_NOT_RETRYABLE = 'skipped_not_retryable'
    SKIPPED_PRIVACY = 'skipped_privacy'
    SKIPPED_RESOLVED = 'skipped_resolved'
    SKIPPED_TERMINAL = 'skipped_terminal'
    SKIPPED_TRANSCRIPTION_PENDING = 'skipped_transcription_pending'
    ERROR = 'error'


class HistoricalSummaryOpenOutcome(StrEnum):
    """``omi_historical_summary_open_total{outcome}``: one per summary-on-open request (T1+)."""

    UNKNOWN = 'unknown'
    EXISTING = 'existing'
    GENERATED = 'generated'
    NOT_FOUND = 'not_found'
    LOCKED = 'locked'
    DISCARDED = 'discarded'
    NOT_HISTORICAL = 'not_historical'
    DISABLED = 'disabled'
    RATE_LIMITED = 'rate_limited'
    GLOBAL_LIMITED = 'global_limited'
    BYOK_REQUIRED = 'byok_keys_required'
    BUDGET = 'budget'
    ATTEMPTS_EXHAUSTED = 'attempts_exhausted'
    BUSY = 'busy'
    EMPTY = 'empty'
    TRANSIENT = 'transient'
    FENCED = 'fenced'


class RecurringProfileOutcome(StrEnum):
    UNKNOWN = 'unknown'
    CREATED = 'created'
    PROMOTED = 'promoted'
    REFRESHED = 'refreshed'
    BOUND = 'bound'
    REJECTED = 'rejected'
    EXPIRED = 'expired'
    EVICTED_CAP = 'evicted_cap'


class RecurringMatchOutcome(StrEnum):
    UNKNOWN = 'unknown'
    MATCHED = 'matched'
    NEW_CANDIDATE = 'new_candidate'
    ABSTAINED_MARGIN = 'abstained_margin'
    OWNER_EXCLUDED = 'owner_excluded'
    NO_OWNER_PRINT = 'no_owner_print'
    CAP = 'cap'


class IdentitySpeechOutcome(StrEnum):
    UNKNOWN = 'unknown'
    OWNER = 'owner'
    PERSON = 'person'
    RECURRING = 'recurring'
    UNNAMED = 'unnamed'


class PipelineLedgerOutcome(StrEnum):
    UNKNOWN = 'unknown'
    OK = 'ok'
    ERROR = 'error'
    DISABLED = 'disabled'
    DUPLICATE = 'duplicate'
    STALE = 'stale'
    ILLEGAL = 'illegal'
    TERMINAL = 'terminal'
    DELETED = 'deleted'
    MISSING = 'missing'


class PipelineLedgerFailureReason(StrEnum):
    UNKNOWN = 'unknown'
    TIMEOUT = 'timeout'
    UNAVAILABLE = 'unavailable'
    PERMISSION = 'permission'
    INVALID = 'invalid'
    OTHER = 'other'


class ChatResponseFailureReason(StrEnum):
    """Why a ``chat_response`` journey ended in ``failure`` (``omi_journey_failure_reason_total``).

    Mapped from the values the chat path stages in ``callback_data['error']`` by
    ``chat_response_failure_reason``. Exception class names are folded to a member
    there, so no raw class name or message text reaches a label.
    """

    UNKNOWN = 'unknown'
    IDLE_TIMEOUT = 'idle_timeout'
    SETUP_TIMEOUT = 'setup_timeout'
    SETUP_FAILURE = 'setup_failure'
    TIMEOUT = 'timeout'
    PROVIDER_ERROR = 'provider_error'
    PROVIDER_REFUSAL = 'provider_refusal'
    EMPTY_ANSWER = 'empty_answer'
    STREAM_FAILURE = 'stream_failure'
    PERSISTENCE_FAILURE = 'persistence_failure'
    AGENT_TURN_BUDGET = 'agent_turn_budget'
    AGENT_TOOL_BUDGET = 'agent_tool_budget'
    AGENT_TOKEN_BUDGET = 'agent_token_budget'
    TOOL_SAFETY_STOP = 'tool_safety_stop'


class ListenProducerWaitOutcome(StrEnum):
    """``omi_listen_producer_wait_total{outcome}``: how a returning phone's wait for its recording ended (SCA-9435)."""

    UNKNOWN = 'unknown'
    CLAIMED = 'claimed'  # the old connection let go
    NEW_RECORDING = 'new_recording'  # the recording had ended
    IN_USE = 'in_use'  # the old connection still gets sound
    OVERLAP = 'overlap'  # another connection stored sound meanwhile, which the packets held back could repeat
    NO_ANSWER = 'no_answer'  # the old connection counts as open, and its process never answered
    STILL_STORING = 'still_storing'  # it answered, but had not finished storing its sound in time
    PHONE_LEFT = 'phone_left'
    DRAINING = 'draining'
    FULL = 'full'
    ERROR = 'error'


class ListenNoAudioCloseReason(StrEnum):
    """How an accepted /v4/listen session that never sent audio was closed, as the server observed it."""

    UNKNOWN = 'unknown'
    CLIENT_CLOSE_NORMAL = 'client_close_normal'
    CLIENT_CLOSE_ABNORMAL = 'client_close_abnormal'
    SERVER_CLOSE = 'server_close'
    NO_CLOSE_FRAME = 'no_close_frame'


# Values staged on callback_data['error'] by utils.retrieval (agentic, graph) and utils.chat_turn.
_CHAT_STAGED_FAILURE_REASONS: dict[str, ChatResponseFailureReason] = {
    'idle_timeout': ChatResponseFailureReason.IDLE_TIMEOUT,
    'setup_timeout': ChatResponseFailureReason.SETUP_TIMEOUT,
    'setup_failure': ChatResponseFailureReason.SETUP_FAILURE,
    'empty_answer': ChatResponseFailureReason.EMPTY_ANSWER,
    'provider_refusal': ChatResponseFailureReason.PROVIDER_REFUSAL,
    'stream_failure': ChatResponseFailureReason.STREAM_FAILURE,
    'deadline': ChatResponseFailureReason.TIMEOUT,
    'turn_budget': ChatResponseFailureReason.AGENT_TURN_BUDGET,
    'tool_budget': ChatResponseFailureReason.AGENT_TOOL_BUDGET,
    'token_budget': ChatResponseFailureReason.AGENT_TOKEN_BUDGET,
    'tool_safety_stop': ChatResponseFailureReason.TOOL_SAFETY_STOP,
}
# Exception class names that reach callback_data['error'] as type(error).__name__.
_CHAT_EXCEPTION_FAILURE_REASONS: dict[str, ChatResponseFailureReason] = {
    'TimeoutError': ChatResponseFailureReason.TIMEOUT,
    'TimeoutException': ChatResponseFailureReason.TIMEOUT,
    'DeadlineExceeded': ChatResponseFailureReason.TIMEOUT,
    'APITimeoutError': ChatResponseFailureReason.TIMEOUT,
    'ConnectTimeout': ChatResponseFailureReason.TIMEOUT,
    'ReadTimeout': ChatResponseFailureReason.TIMEOUT,
    'WriteTimeout': ChatResponseFailureReason.TIMEOUT,
    'PoolTimeout': ChatResponseFailureReason.TIMEOUT,
    'APIError': ChatResponseFailureReason.PROVIDER_ERROR,
    'APIStatusError': ChatResponseFailureReason.PROVIDER_ERROR,
    'APIConnectionError': ChatResponseFailureReason.PROVIDER_ERROR,
    'AuthenticationError': ChatResponseFailureReason.PROVIDER_ERROR,
    'BadRequestError': ChatResponseFailureReason.PROVIDER_ERROR,
    'InternalServerError': ChatResponseFailureReason.PROVIDER_ERROR,
    'OverloadedError': ChatResponseFailureReason.PROVIDER_ERROR,
    'RateLimitError': ChatResponseFailureReason.PROVIDER_ERROR,
    'HTTPStatusError': ChatResponseFailureReason.PROVIDER_ERROR,
    'TransportError': ChatResponseFailureReason.PROVIDER_ERROR,
    'NetworkError': ChatResponseFailureReason.PROVIDER_ERROR,
    'ProtocolError': ChatResponseFailureReason.PROVIDER_ERROR,
    'ProxyError': ChatResponseFailureReason.PROVIDER_ERROR,
    'DecodingError': ChatResponseFailureReason.PROVIDER_ERROR,
    'ConnectError': ChatResponseFailureReason.PROVIDER_ERROR,
    'ReadError': ChatResponseFailureReason.PROVIDER_ERROR,
    'RemoteProtocolError': ChatResponseFailureReason.PROVIDER_ERROR,
    'WriteError': ChatResponseFailureReason.PROVIDER_ERROR,
}
_CHAT_STAGE_PREFIX_DEFAULTS: tuple[tuple[str, ChatResponseFailureReason], ...] = (
    ('provider_', ChatResponseFailureReason.PROVIDER_ERROR),
    ('setup_', ChatResponseFailureReason.SETUP_FAILURE),
    ('stream_', ChatResponseFailureReason.STREAM_FAILURE),
)
_EXCEPTION_CLASS_NAME = re.compile(r'[A-Z][A-Za-z0-9_]{0,79}')


def chat_response_failure_reason(staged: object) -> ChatResponseFailureReason:
    """Fold a staged chat error value (sentinel or exception class name) to a member; never raises."""
    if not isinstance(staged, str):
        return ChatResponseFailureReason.UNKNOWN
    if staged in _CHAT_STAGED_FAILURE_REASONS:
        return _CHAT_STAGED_FAILURE_REASONS[staged]
    # Stage-prefixed exception classes preserve the stage reason when not a known timeout/provider class.
    for prefix, stage_default in _CHAT_STAGE_PREFIX_DEFAULTS:
        if staged.startswith(prefix):
            error_type = exception_class_name(staged)
            if error_type is not None:
                mapped = _CHAT_EXCEPTION_FAILURE_REASONS.get(error_type)
                if prefix == 'setup_' and mapped is ChatResponseFailureReason.TIMEOUT:
                    return ChatResponseFailureReason.SETUP_TIMEOUT
                return mapped or stage_default
    return _CHAT_EXCEPTION_FAILURE_REASONS.get(staged, ChatResponseFailureReason.UNKNOWN)


class BackgroundSttResumeReason(StrEnum):
    """``omi_listen_background_stt_resumes_total{reason}``: why a paused Listen vendor socket reopened (SCA-3656)."""

    UNKNOWN = 'unknown'
    FOREGROUND = 'foreground'
    FALLBACK = 'fallback'


class BackgroundSttResumeOutcome(StrEnum):
    """``omi_listen_background_stt_resumes_total{outcome}``: result of reopening a paused Listen vendor socket."""

    UNKNOWN = 'unknown'
    OPENED = 'opened'
    UNAVAILABLE = 'unavailable'


class BackgroundSttCustodyOutcome(StrEnum):
    """``omi_listen_background_stt_finalized_captures_total{outcome}``: first terminal receipt of a paused capture (SCA-3656)."""

    UNKNOWN = 'unknown'
    GO_CLAIMED = 'go_claimed'
    PYTHON_FALLBACK_FRESH = 'python_fallback_fresh'
    PYTHON_FALLBACK_EXISTING = 'python_fallback_existing'


class BatchRealtimeWebhookOutcome(StrEnum):
    """``omi_batch_realtime_webhook_dispatch_total{outcome}``: batch-arrival realtime webhook/app dispatch (SCA-3363)."""

    UNKNOWN = 'unknown'
    DISPATCHED = 'dispatched'
    SKIPPED_DISABLED = 'skipped_disabled'
    SKIPPED_EMPTY = 'skipped_empty'
    SKIPPED_LOCKED = 'skipped_locked'
    SKIPPED_REDRIVE = 'skipped_redrive'
    SKIPPED_LIVE_COVERED = 'skipped_live_covered'
    SKIPPED_STALE = 'skipped_stale'
    SKIPPED_NO_CONSUMER = 'skipped_no_consumer'
    SKIPPED_DEDUPE = 'skipped_dedupe'
    DROPPED_FULL = 'dropped_full'
    DROPPED_SHUTDOWN = 'dropped_shutdown'
    ERROR = 'error'


class SpeakerLabelRerunOutcome(StrEnum):
    """``omi_speaker_label_rerun_total{stage,outcome}``: closed outcomes for background labels-only speaker reruns."""

    UNKNOWN = 'unknown'
    ENQUEUED = 'enqueued'
    WOULD_ENQUEUE = 'would_enqueue'
    DUPLICATE = 'duplicate'
    DUPLICATE_SLOT_KEPT = 'duplicate_slot_kept'
    CAPPED = 'capped'
    UNCONFIGURED = 'unconfigured'
    SATURATED = 'saturated'
    FAILED = 'failed'
    ARMED = 'armed'
    WAKE_FAILED = 'wake_failed'
    COMMITTED = 'committed'
    CAS_REFUSED = 'cas_refused'
    NOT_RESOLVED = 'not_resolved'
    RECEIPT_UNAVAILABLE = 'receipt_unavailable'
    DROPPED_BUSY = 'dropped_busy'
    SKIPPED_OFF = 'skipped_off'
    SKIPPED_CAP = 'skipped_cap'
    SKIPPED_CAP_UNAVAILABLE = 'skipped_cap_unavailable'
    SKIPPED_ID_MISMATCH = 'skipped_id_mismatch'
    SKIPPED_ALREADY_RESOLVED = 'skipped_already_resolved'
    SKIPPED_TRANSCRIPT_CHANGED = 'skipped_transcript_changed'
    SKIPPED_MISSING = 'skipped_missing'
    SKIPPED_NOT_COMPLETED = 'skipped_not_completed'
    SKIPPED_DELETED = 'skipped_deleted'
    SKIPPED_DISCARDED = 'skipped_discarded'
    SKIPPED_LOCKED = 'skipped_locked'
    SKIPPED_CHANNEL_SOURCE = 'skipped_channel_source'
    SKIPPED_PRIVATE_CLOUD_DISABLED = 'skipped_private_cloud_disabled'
    SKIPPED_MISSING_REVISION = 'skipped_missing_revision'
    SKIPPED_SPLIT_BY_FINAL_PASS = 'skipped_split_by_final_pass'


class ChatBudgetSynthesisReason(StrEnum):
    """``omi_chat_budget_synthesis_total{reason,outcome}``: why bounded final synthesis ran (SCA-7928)."""

    UNKNOWN = 'unknown'
    TURN_BUDGET = 'turn_budget'
    TOOL_BUDGET = 'tool_budget'


class TranscriptRecallMissOutcome(StrEnum):
    """``omi_chat_transcript_recall_miss_total{outcome}``: what was sent after a literal search missed."""

    UNKNOWN = 'unknown'
    ANSWERED_OTHER_EVIDENCE = 'answered_other_evidence'
    HONEST_NOT_FOUND = 'honest_not_found'
    UNKNOWN_SOURCE = 'unknown_source'
    BLANKED_LINE = 'blanked_line'
    FIXED_SENTENCE = 'fixed_sentence'


def exception_class_name(value: object) -> str | None:
    """Extract the exception class from a bare or stage-prefixed chat error."""
    if isinstance(value, str):
        error_type = value
        for prefix, _ in _CHAT_STAGE_PREFIX_DEFAULTS:
            if error_type.startswith(prefix):
                error_type = error_type.removeprefix(prefix)
                break
        if _EXCEPTION_CLASS_NAME.fullmatch(error_type):
            return error_type
    return None
