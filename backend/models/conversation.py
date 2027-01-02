import logging
import re
from datetime import datetime
from collections.abc import Mapping
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from models.finalization_owner import ENGINE_FIELD, EPOCH_FIELD, python_owns_finalization
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from pydantic.json_schema import SkipJsonSchema

import config.speaker_match_scores as match_scores
import config.owner_recognition_diagnostics as owner_diagnostics

from pydantic import (
    BaseModel,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    field_validator,
    model_serializer,
    model_validator,
)

from models.recorded_span import RecordedClock
from models.audio_file import AudioFile
from models.playback_spans import display_audio
from models.calendar_context import CalendarMeetingContext
from models.chat import Message
from models.client_processing import ClientProcessing
from models.conversation_enums import (
    CategoryEnum,
    ContentKind,
    ConversationProcessingState,
    ConversationSource,
    ConversationStatus,
    ConversationVisibility,
    ExternalIntegrationConversationSource,
)
from models.conversation_photo import ConversationPhoto
from models.geolocation import Geolocation
from models.note_claims import compact_claim_projection, current_note_claims
from pydantic import field_serializer
from models.other import Person
from models.speaker_exclusion import receipt_excluded_speakers
from models.structured import MeetingType, Structured
from models.transcript_segment import legacy_conversation_segment_id, TranscriptSegment
from utils.capture_evidence import ledger_bound_incomplete

# Only locally-defined symbols are exported. Use canonical modules for moved types:
#   models.conversation_enums, models.structured, models.audio_file, etc.
__all__ = [
    'AppResult',
    'AudioTimelineProvenance',
    'BulkAssignSegmentsRequest',
    'CalendarEventLink',
    'Conversation',
    'ConversationFinalizationStatusResponse',
    'ConversationMutationResponse',
    'ConversationSyncConflictResponse',
    'ConversationSyncOperation',
    'ConversationSyncMutationRequest',
    'ConversationSyncMutationResponse',
    'ConversationSyncState',
    'CreateConversation',
    'CreateConversationResponse',
    'DeleteActionItemRequest',
    'ExternalIntegrationCreateConversation',
    'MergeConversationsRequest',
    'MergeConversationsResponse',
    'MergeJobStatusResponse',
    'PluginResult',
    'ProcessConversationRequest',
    'SearchRequest',
    'SetConversationStarredOperation',
    'SetConversationTitleOperation',
    'TranscriptMatchSnippet',
    'SharedActionItem',
    'SharedAppResult',
    'SharedConversationChatHistoryMessage',
    'SharedConversationChatRequest',
    'SharedConversationChatResponse',
    'SharedConversationResponse',
    'SharedEvent',
    'SharedParticipant',
    'SharedPerson',
    'SharedPluginResult',
    'SharedSection',
    'SharedStructured',
    'SharedTranscriptSegment',
    'project_shared_conversation',
    'SetConversationActionItemsStateRequest',
    'SetConversationEventsStateRequest',
    'TestPromptRequest',
    'UpdateActionItemDescriptionRequest',
    'UpdateSegmentTextRequest',
    'UpdateSummaryRequest',
]


class SharedConversationChatHistoryMessage(BaseModel):
    model_config = {'extra': 'forbid'}

    role: Literal['user', 'assistant']
    content: str = Field(min_length=1, max_length=2000, strict=True)

    @field_validator('content')
    @classmethod
    def validate_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError('content must not be blank')
        return stripped


class SharedConversationChatRequest(BaseModel):
    model_config = {'extra': 'forbid'}

    conversation_id: str = Field(min_length=1, max_length=128, strict=True)
    question: str = Field(min_length=1, max_length=2000, strict=True)
    history: List[SharedConversationChatHistoryMessage] = Field(max_length=8)

    @field_validator('conversation_id', 'question')
    @classmethod
    def validate_non_blank_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError('value must not be blank')
        return stripped


class SharedConversationChatResponse(BaseModel):
    model_config = {'extra': 'forbid'}

    message: str = Field(min_length=1, strict=True)
    remaining_free_questions: int | None = Field(default=None, ge=0)


_EMAIL_RE = re.compile(r'[^\s@]+@[^\s@]+\.[^\s@]+')


class SharedActionItem(BaseModel):
    """Public share projection of an action item."""

    model_config = {'extra': 'ignore'}

    description: str
    completed: bool = False
    owner_name: Optional[str] = None
    due_at: Optional[datetime] = None
    due_certainty: Optional[Literal['confirmed', 'tentative']] = None
    context: Optional[str] = None

    @field_validator('owner_name', mode='before')
    @classmethod
    def drop_email_shaped_owner(cls, value):
        # owner_name is a display name. An address here is not a public name.
        if isinstance(value, str) and _EMAIL_RE.search(value):
            return None
        return value


class SharedSection(BaseModel):
    """Public note content linked to the transcript segments on the same share payload."""

    model_config = {'extra': 'ignore'}

    heading: str
    body_markdown: str
    kind: Literal['main', 'side_notes'] = 'main'
    source_segment_ids: List[str] = Field(default_factory=list)


class SharedEvent(BaseModel):
    """Public share projection of a structured event."""

    model_config = {'extra': 'ignore'}

    title: str
    description: str = ''
    start: datetime
    duration: int = 30
    created: bool = False


class SharedParticipant(BaseModel):
    """Public share projection of a meeting participant — never an email."""

    model_config = {'extra': 'ignore'}

    name: Optional[str] = None
    organization: Optional[str] = None
    role: Optional[str] = None
    is_ai_agent: bool = False
    source: Optional[Literal['roster', 'transcript']] = None


class SharedStructured(BaseModel):
    """Public share projection of conversation structure."""

    model_config = {'extra': 'ignore'}

    title: str = ''
    overview: str = ''
    # NEUTRAL_EMOJI (models.conversation_emoji): a shared row that never carried
    # an emoji shows the neutral one, not the "unset" brain sentinel.
    emoji: str = '💬'
    category: CategoryEnum = CategoryEnum.other
    sections: List[SharedSection] = Field(default_factory=list)
    action_items: List[SharedActionItem] = Field(default_factory=list)
    events: List[SharedEvent] = Field(default_factory=list)
    meeting_type: Optional[MeetingType] = None
    participants: List[SharedParticipant] = Field(default_factory=list)

    @model_serializer(mode='wrap')
    def _omit_unset_rich_fields(self, handler):
        # Same contract as Structured: rich-only keys absent from the source
        # document must not materialize as null/[] on the public payload.
        data = handler(self)
        for field_name in ('meeting_type', 'participants'):
            if field_name not in self.model_fields_set:
                data.pop(field_name, None)
        return data

    @field_validator('participants', mode='before')
    @classmethod
    def drop_unidentifiable_participants(cls, value):
        # A participant with no public name carries no identifying public
        # information (emails never leave the private note), so it drops out of
        # the share projection rather than surfacing as an empty shell.
        if not isinstance(value, list):
            return value
        kept = []
        for item in value:
            name = item.get('name') if isinstance(item, Mapping) else getattr(item, 'name', None)
            if isinstance(name, str) and name.strip():
                kept.append(item)
        return kept


class SharedTranscriptSegment(BaseModel):
    """Public share projection of a transcript turn."""

    model_config = {'extra': 'ignore'}

    id: Optional[str] = None
    text: str
    original_text: Optional[str] = None
    speaker: Optional[str] = 'SPEAKER_00'
    speaker_id: Optional[int] = None
    is_user: bool
    person_id: Optional[str] = None
    start: float
    end: float

    @model_serializer(mode='wrap')
    def omit_absent_original(self, handler):
        data = handler(self)
        if self.original_text is None:
            data.pop('original_text', None)
        return data


class SharedAppResult(BaseModel):
    model_config = {'extra': 'ignore'}

    app_id: Optional[str]
    content: str


class SharedPluginResult(BaseModel):
    model_config = {'extra': 'ignore'}

    plugin_id: Optional[str]
    content: str


class SharedPerson(BaseModel):
    """Speaker-label projection for a shared conversation."""

    model_config = {'extra': 'ignore'}

    id: str
    name: str


# Explicit allowlist: do not inherit Conversation and do not extra='allow'.
# New Conversation fields and stored-document extras must not appear here.
class SharedConversationResponse(BaseModel):
    """Public unauthenticated shared-conversation payload. Only declared fields are returned."""

    model_config = {'extra': 'ignore'}

    id: str
    created_at: datetime
    started_at: Optional[datetime]
    finished_at: Optional[datetime]
    language: Optional[str] = None
    source: Optional[ConversationSource] = ConversationSource.omi
    status: Optional[ConversationStatus] = ConversationStatus.completed
    visibility: ConversationVisibility = ConversationVisibility.private
    structured: SharedStructured
    transcript_segments: List[SharedTranscriptSegment] = Field(default_factory=list)
    apps_results: List[SharedAppResult] = Field(default_factory=list)
    plugins_results: List[SharedPluginResult] = Field(default_factory=list)
    people: List[SharedPerson] = Field(default_factory=list)


def project_shared_conversation(conversation: 'Conversation', people: List[Person]) -> SharedConversationResponse:
    if is_pre_pairing_quarantined(conversation):
        raise ValueError('Quarantined conversation cannot be shared')
    payload = conversation.model_dump()
    payload['people'] = [{'id': person.id, 'name': person.name} for person in people]
    return SharedConversationResponse.model_validate(payload)


# TODO: remove this class when the app is updated to use apps_results
class PluginResult(BaseModel):
    plugin_id: Optional[str]
    content: str


class AppResult(BaseModel):
    app_id: Optional[str]
    content: str


class CalendarEventLink(BaseModel):
    """Links a conversation to a Google Calendar event."""

    event_id: str = Field(description="Google Calendar event ID")
    title: str = Field(description="Calendar event title")
    attendees: List[str] = Field(default=[], description="List of attendee display names for UI")
    attendee_emails: List[str] = Field(default=[], description="List of attendee email addresses")
    start_time: datetime = Field(description="Event start time")
    end_time: datetime = Field(description="Event end time")
    html_link: Optional[str] = Field(default=None, description="Direct link to open event in Google Calendar")


class ConversationAudioSpan(BaseModel):
    """Maps one captured audio_file part into the dense conversation MP3.

    wall_offset is seconds relative to conversation.started_at (the same basis
    as TranscriptSegment.start); artifact_offset is seconds into the MP3. The
    >90s inter-part gaps are collapsed in the artifact, so segment-level seek is
    span arithmetic: artifact_pos = artifact_offset + (segment.start - wall_offset).
    """

    file_id: str
    wall_offset: float
    artifact_offset: float
    len: float


class AudioTimelineProvenance(BaseModel):
    """Audio-timeline v2 provenance marker on eligible conversation rows.

    Present only on single-channel, server-STT live captures admitted under
    AUDIO_TIMELINE_V2: both transcript segment offsets and audio chunk starts
    are projections of one capture sample cursor anchored at the conversation's
    first accepted audio sample (started_at is that origin, pinned once).
    Absent on legacy, resumed-v1, multi-channel, custom-STT, sync-merged or
    mixed-source rows.
    """

    version: int


class ConversationAudio(BaseModel):
    """Stamp for the conversation-level playback artifact (playback/{uid}/{conv}/conversation.mp3).

    audio_files_fingerprint identifies the audio_files content the artifact was
    built from; a mismatch with the doc's current audio_files means the artifact
    is stale and must be rebuilt.
    """

    audio_files_fingerprint: str
    duration: float  # wall-clock seconds: last span wall_offset + len
    captured_duration: float  # seconds of actual audio: sum of span lens
    spans: List[ConversationAudioSpan] = []
    content_type: str = 'audio/mpeg'
    built_at: Optional[datetime] = None


class TranscriptMatchSnippet(BaseModel):
    """Grep-style transcript hit returned on conversation search for seek-to-moment UX."""

    text: str
    segment_id: Optional[str] = None
    start: Optional[float] = None
    end: Optional[float] = None
    start_ms: Optional[int] = None
    end_ms: Optional[int] = None
    speaker_id: Optional[int] = None


class CaptureGroupMember(BaseModel):
    id: str
    source: Optional[str] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class CaptureGroup(BaseModel):
    """Conversations from different capture surfaces that recorded one event.

    Server-authored by ``database.capture_groups`` only after the captures are
    shown to share speech. ``id`` is the event identity and never changes when
    ``primary_id`` (the longest capture) does. Clients present the group as one
    row and keep every member reachable.
    """

    id: str
    primary_id: str
    revision: int = 1
    members: List[CaptureGroupMember] = []


class ConversationSpeakers(BaseModel):
    """Server-authored meaning of this conversation's ``speaker_id`` values.

    ``resolved``: re-diarized from the stored audio, so each ``speaker_id`` is one
    voice for the whole conversation. ``capture``: one uninterrupted capture
    diarized it, so capture's ids are that diarization. ``unavailable``: capture
    restarted its numbering (reconnects, failovers, uploaded chunks) and no
    stored audio could resolve it, so ids are not people and must not be counted.
    ``participant_speaker_ids`` lists the voices that spoke enough to count as
    participants; it is empty when the status is ``unavailable``.
    """

    status: Literal['resolved', 'capture', 'unavailable']
    version: int = 1
    participant_speaker_ids: List[int] = []
    input_membership_sha256: SkipJsonSchema[Optional[str]] = Field(default=None, exclude=True)
    owner_profile_compared: SkipJsonSchema[Optional[bool]] = Field(default=None, exclude=True)

    @model_serializer(mode='wrap')
    def _serialize_storage_receipts(self, handler, info):
        data = handler(self)
        excluded = info.exclude if isinstance(info.exclude, (dict, set, frozenset)) else ()
        included = info.include
        if (
            info.mode != 'json'
            and self.input_membership_sha256 is not None
            and 'input_membership_sha256' not in excluded
            and (included is None or 'input_membership_sha256' in included)
        ):
            data['input_membership_sha256'] = self.input_membership_sha256
        if (
            info.mode != 'json'
            and 'owner_profile_compared' not in excluded
            and (included is None or 'owner_profile_compared' in included)
        ):
            # A downgraded pass must clear a receipt left by a previous map merge.
            data['owner_profile_compared'] = self.owner_profile_compared
        return data


class CaptureEvidenceMetadata(BaseModel):
    """Internal S1 receipt. Missing source positions are explicitly unknown."""

    version: Literal[1] = 1
    capability: Literal['source_position', 'stable_artifact', 'unknown']
    coverage: Optional[Literal['unknown', 'incomplete', 'mapped']] = None
    origin: Optional[str] = None
    reason: Optional[str] = None
    capture_root: Optional[str] = None
    channel: Optional[str] = None
    clock_epoch: Optional[str] = None
    source_start: Optional[int] = None
    source_end: Optional[int] = None
    runs: Optional[List[Dict[str, Any]]] = None
    receipts: Optional[List[Dict[str, Any]]] = None
    conflicts: Optional[int] = None
    proof: Optional[str] = None
    lifetime: Optional[Dict[str, Any]] = None


class RecordAudioPartial(BaseModel):
    """Available transcript is incomplete; this never certifies a complete seal."""

    version: Literal[1] = 1
    reason: Literal['tail_lagging', 'budget_limit', 'tail_lost_or_unproven']
    generation: int = 0
    applied_generation: int = 0


class RecordingPiece(BaseModel):
    recording_id: str
    audio_file_id: str
    start: float = Field(ge=0)
    end: float = Field(ge=0)


class LiveSummaryPreview(BaseModel):
    structured: Structured
    summary_covers_through: datetime


class Conversation(BaseModel):
    # Internal capture end and admission in Unix seconds. Keep the map out of both API schemas and payloads.
    batch_ambient_clock: SkipJsonSchema[Optional[dict[str, float]]] = Field(default=None, exclude=True)
    title_content_units: float = Field(default=0, exclude=True)
    notes_quality_filter_input_hash: Optional[str] = Field(default=None, exclude=True)
    notes_llm_input_hash: Optional[str] = Field(default=None, exclude=True)
    notes_llm_output_hash: Optional[str] = Field(default=None, exclude=True)
    l1_llm_input_hash: Optional[str] = Field(default=None, exclude=True)
    sync_content_revision: Optional[int] = None
    sync_relevance: Optional[Literal['keep', 'review']] = None
    id: str
    created_at: datetime
    # Firestore's document update time, attached by the database read layer.
    # This is the canonical server revision clients use for cache reconciliation;
    # it is deliberately not derived from started_at/finished_at.
    updated_at: Optional[datetime] = None
    started_at: Optional[datetime]
    finished_at: Optional[datetime]
    capture_timezone: Optional[str] = Field(default=None, max_length=128)
    capture_time_trust: Optional[Literal['untrusted']] = None
    recorded_start: Optional[datetime] = None
    recorded_end: Optional[datetime] = None
    arrival_at: Optional[datetime] = None
    clock: Optional[RecordedClock] = None
    episode_id: Optional[str] = None

    # Server-authored; absent on pre-v3 documents. Never trusted on create requests.
    recording: Optional[bool] = None
    kind: Optional[Literal['conversation', 'voice_work', 'media', 'background']] = None
    home_hidden: Optional[bool] = None
    home_hidden_reason: Optional[str] = None
    outline_kind: SkipJsonSchema[Optional[str]] = None
    tile_state: Optional[Literal['live', 'transcribing', 'writing', 'done', 'failed']] = None
    title_locked: Optional[bool] = None
    recording_pieces: Optional[List[RecordingPiece]] = None
    manual_end: Optional[bool] = None
    # Reliability experiment end_open_conversation: the End instant that closed this conversation (the
    # time the app sent with that End). The app matches its "just ended" Home row to the conversation
    # by it when the End was answered before the conversation existed. Stored only with the experiment on.
    v3_manual_cut_at: SkipJsonSchema[Optional[datetime]] = None
    summary_covers_through: Optional[datetime] = None
    live_summary: Optional[LiveSummaryPreview] = None
    v3_pending: SkipJsonSchema[Optional[bool]] = Field(default=None, exclude=True)
    v3_quiet_repair: SkipJsonSchema[bool] = Field(default=False, exclude=True)
    # The person asked for the notes of a quiet card again: it is still no new conversation to their webhook or a push.
    v3_created_withheld: SkipJsonSchema[bool] = Field(default=False, exclude=True)
    v3_derived: SkipJsonSchema[Optional[bool]] = None
    v3_recording_ids: SkipJsonSchema[Optional[List[str]]] = None
    v3_process_pending: SkipJsonSchema[Optional[bool]] = None
    v3_rewrites: SkipJsonSchema[Optional[int]] = None
    # The outline title repeats a neighbouring card's: the first notes may replace it (v3/retitle.mark_repeats).
    v3_title_repeats: SkipJsonSchema[Optional[bool]] = None
    backfilled: SkipJsonSchema[Optional[bool]] = None
    # Server-authored at create, never changed: old backfill (T1+, config/historical_tier.py)
    # carries a transcript and deterministic title; its summary runs only on open.
    processing_tier: Optional[Literal['historical']] = None
    # Read projection, never stored: open this row through POST .../summary/open.
    summary_on_open: Optional[bool] = None

    source: Optional[ConversationSource] = ConversationSource.omi
    language: Optional[str] = None  # applies only to Friend # TODO: once released migrate db to default 'en'

    # True when this conversation was transcribed on a third-party (custom STT)
    # provider, so no Omi transcription credits were consumed. Provenance for
    # the isolated fair-use lane and the conversation-processing credit gate:
    # custom-STT still hits LLM/post-processing metering (#7690).
    uses_custom_stt: bool = False
    # Server route arbitration; canonical writers preserve the durable value.
    record_lane_owner: SkipJsonSchema[str | None] = Field(default=None, exclude=True)
    record_audio_partial: Optional[RecordAudioPartial] = None

    structured: Structured

    @field_serializer('structured', mode='wrap')
    def _serialize_current_note_claims(self, structured, handler):
        data = handler(structured)
        if isinstance(data, dict) and isinstance(data.get('note_claims'), list):
            data['note_claims'] = compact_claim_projection(current_note_claims(data))
        return data

    # Untrusted client-authored display projection. Sibling of structured, never
    # inside it or external_data. Display only — never an input to intelligence.
    client_processing: Optional[ClientProcessing] = None
    # Why `structured` holds the §1.7 deterministic minimum instead of an
    # enriched summary. Server-authored; absent on every enriched conversation.
    # Clients read `client_processing` first — see the enum's docstring.
    processing_state: Optional[ConversationProcessingState] = None
    # Server-authored. True only when durable finalization exhausted its retry
    # budget on a transient provider/parser/worker failure and the row has
    # transcript or photos, so ``POST /v1/conversations/{id}/reprocess`` can
    # still produce a summary. ``structured.title`` then holds the
    # deterministic title. Never set when the model ran and found nothing to
    # summarize. Successful enrichment clears it. A separate field rather than
    # a ``processing_state`` value: released clients decode that enum strictly.
    summary_retryable: Optional[bool] = None
    # Server-authored Home row contract on list reads (utils/conversations/home_step.py):
    # ready | transcribing | writing_notes | failed | noise. Omitted when unset.
    home_step: SkipJsonSchema[Optional[Literal['ready', 'transcribing', 'writing_notes', 'failed', 'noise']]] = None
    # Read-time projection: 'overdue' for an expired wait without a failure receipt,
    # 'failed' for a failure receipt that makes summary retry return transcription_pending.
    transcription_wait: SkipJsonSchema[Optional[Literal['overdue', 'failed']]] = None
    # Read-time observation of a matching current batch job on the authenticated owner's recording.
    transcription_admission: SkipJsonSchema[Optional[Literal['allowance_held', 'processing']]] = None
    transcript_segments: List[TranscriptSegment] = []
    transcript_segments_compressed: Optional[bool] = False
    geolocation: Optional[Geolocation] = None
    photos: List[ConversationPhoto] = []
    audio_files: List[AudioFile] = []
    audio_status: Optional[Literal['sound unavailable']] = None
    conversation_audio: Optional[ConversationAudio] = None
    private_cloud_sync_enabled: bool = False
    # Audio-timeline v2 provenance (absent on legacy and ineligible rows).
    audio_timeline: Optional[AudioTimelineProvenance] = None
    # S1 internal receipt is written explicitly at existing persistence seams.
    capture_evidence: Optional[CaptureEvidenceMetadata] = Field(default=None, exclude=True)
    # Public coverage projection only; the source-position receipt stays internal.
    capture_coverage: Optional[Literal['unknown', 'incomplete', 'mapped']] = None

    @model_validator(mode='before')
    @classmethod
    def _project_capture_coverage(cls, data):
        if isinstance(data, dict):
            evidence = data.get('capture_evidence')
            coverage = (
                evidence.get('coverage') if isinstance(evidence, Mapping) else getattr(evidence, 'coverage', None)
            )
            if coverage == 'incomplete' and ledger_bound_incomplete(evidence):
                # Clients render 'incomplete' as lost audio. A live committed
                # proof whose only incompleteness is evicted ledger runs
                # observed no loss, so it must not surface as a partial recording.
                coverage = 'mapped'
            if coverage in ('unknown', 'incomplete', 'mapped'):
                return {**data, 'capture_coverage': coverage}
        return data

    # Voices whose whole-voice `not_a_person` decision still wins the manual
    # speaker receipt. Server-authored projection of the internal receipt (the
    # receipt itself is never serialized): clients use it to reconcile live
    # exclusions against receipt authority — a partial manual-positive
    # projection cannot distinguish a range-only label (the exclusion stands)
    # from a selected-segment superseder (the exclusion is retired), but the
    # receipt can. Null on conversations without any manual speaker decision.
    excluded_speakers: Optional[List[int]] = None

    @model_validator(mode='before')
    @classmethod
    def _project_excluded_speakers(cls, data):
        if isinstance(data, dict) and 'excluded_speakers' not in data:
            receipt = data.get('manual_speaker_assignments')
            if isinstance(receipt, Mapping):
                # Emit the projection whenever a manual receipt exists, empty
                # set included: a selected-segment superseder or cross-client
                # restoration that removed the last not_a_person decision must
                # read as an authoritative `[]`. Leaving it null would make
                # clients treat the response as an old server without the
                # projection and fall back to the lossy whole-cluster
                # heuristic, so the exclusion could never retire locally.
                return {**data, 'excluded_speakers': receipt_excluded_speakers(receipt)}
        return data

    # Absent on conversations processed before speakers were resolved: count no ids as people.
    speaker_resolution: Optional[ConversationSpeakers] = None
    speaker_match_scores: SkipJsonSchema[Optional[List[Dict[str, Any]]]] = Field(default=None, exclude=True)

    owner_recognition_diagnostics: SkipJsonSchema[Optional[Dict[str, Any]]] = Field(default=None, exclude=True)

    @field_validator('owner_recognition_diagnostics', mode='before')
    @classmethod
    def _validate_owner_diagnostics(cls, value):
        return owner_diagnostics.normalize(value) or None

    @field_validator('speaker_match_scores', mode='before')
    @classmethod
    def _validate_match_scores(cls, value):
        # Some mutation owners return a stored document with a readable
        # transcript. Without a uid this model must omit, never decrypt, its
        # optional raw score blob. Covers factory and direct model callers.
        if value is None:
            return None
        try:
            return match_scores.normalize(value)
        except Exception:
            match_scores.record_failure(logging.getLogger(__name__), reason='malformed_doc')
            return None

    @model_validator(mode='after')
    def _collect_match_scores(self):
        try:
            updates = [s.speaker_match_scores for s in self.transcript_segments if s.speaker_match_scores]
            if updates:
                self.speaker_match_scores = match_scores.merge(self.speaker_match_scores, updates)
        except Exception:
            self.speaker_match_scores = None
            match_scores.record_failure(logging.getLogger(__name__), reason='malformed_doc')
        return self

    @model_serializer(mode='wrap')
    def _serialize_match_scores(self, handler, info):
        data = handler(self)
        if self.audio_status is None or info.mode == 'python':
            data.pop('audio_status', None)
        if self.audio_status is not None and info.mode == 'python':
            # Never persist an incomplete playback list from a display model.
            data.pop('audio_files', None)
            data.pop('conversation_audio', None)
        if not self.processing_deferred and 'processing_deferred' not in self.model_fields_set:
            data.pop('processing_deferred', None)
        if self.live_summary is None:
            data.pop('live_summary', None)
        for name in ('home_step', 'transcription_wait', 'transcription_admission', 'lock_reason'):
            if getattr(self, name) is None:
                data.pop(name, None)
        for name in ('processing_tier', 'summary_on_open'):
            if getattr(self, name) is None:
                data.pop(name, None)
        if info.mode == 'python' and self.owner_recognition_diagnostics:
            excluded = info.exclude or ()
            included = info.include
            if owner_diagnostics.FIELD not in excluded and (included is None or owner_diagnostics.FIELD in included):
                data[owner_diagnostics.FIELD] = owner_diagnostics.normalize(self.owner_recognition_diagnostics)
        if info.mode == 'python' and self.speaker_match_scores is not None:
            excluded = info.exclude or ()
            included = info.include
            if 'speaker_match_scores' not in excluded and (included is None or 'speaker_match_scores' in included):
                try:
                    data['speaker_match_scores'] = match_scores.merge(None, self.speaker_match_scores)
                except Exception:
                    match_scores.record_failure(logging.getLogger(__name__), reason='malformed_doc')
        return data

    # Meeting-note screenshots are deliberately NOT a field here. Building the set means minting
    # fresh 60-minute signed URLs for every persisted frame, which no ordinary conversation read
    # should pay for, so nothing ever populated it and the field was permanently None. A field
    # that always says nothing is worse than absent on the most widely consumed model in the
    # product: it tells every client — iOS, Android, web — that a conversation carries its
    # screenshots inline, when the only way to get them is
    # GET /v1/conversations/{id}/screenshots. It also pulled ConversationScreenFrameSet into the
    # mobile Dart schema group, where the generator could not resolve it. Callers that want the
    # set inline: utils.screen_frames.enforcement.build_frame_set_response.
    # Per-conversation opt-out of including screenshots in the public shared
    # note. Default true (David's ruling 2026-08-20) — shared notes include
    # screenshots unless the owner explicitly turns this off.
    screenshot_sharing_enabled: bool = True

    apps_results: List[AppResult] = []
    suggested_summarization_apps: List[str] = []

    # plugins_results for backward compatibility with the old memories routes and app
    plugins_results: List[PluginResult] = []

    user_corrections: List[Dict] = Field(default_factory=list)
    user_overview: Optional[str] = None
    user_title: SkipJsonSchema[Any] = Field(default=None, exclude=True)  # Read authority only.

    external_data: Optional[Dict] = None
    app_id: Optional[str] = None
    capture_group: Optional[CaptureGroup] = None
    # Server-only context. These values are never serialized into API responses or notes writes.
    _speech_evidence: Optional[Dict[str, Any]] = PrivateAttr(default=None)
    _pending_merge_check: Any = PrivateAttr(default=None)

    def bind_speech_snapshot(self, raw) -> None:
        from database.conversation_revisions import SnapshotRow

        if self._speech_evidence is not None:
            self._speech_evidence = SnapshotRow.projected(raw, self._speech_evidence)

    _pending_task_capture: Optional[str] = PrivateAttr(default=None)
    _capture_group_member_context: Optional[Dict[str, Any]] = PrivateAttr(default=None)
    _tasks_left_out: List[Any] = PrivateAttr(default_factory=list)  # Stored tasks that are not in these notes.

    content_kind: Optional[ContentKind] = None
    discarded: bool = False
    # True for conversations created via an external data import (e.g. Limitless ZIP).
    # Distinct from source=limitless, which also covers pendant/sync uploads of Limitless audio.
    imported: bool = False
    visibility: ConversationVisibility = ConversationVisibility.private
    starred: bool = False

    # processing_memory_id for backward compatibility with the old memories routes and app
    processing_memory_id: Optional[str] = None

    processing_conversation_id: Optional[str] = None

    status: Optional[ConversationStatus] = ConversationStatus.completed
    is_locked: bool = False
    # Read answer, never stored: why `is_locked` is true when it is not the transcription allowance.
    # 'history' = older than the free plan shows (utils/conversations/history_gate.py).
    lock_reason: SkipJsonSchema[Optional[Literal['history']]] = None
    # Lazy processing (freemium cost cut): True when this desktop conversation was stored as a
    # raw transcript with no LLM enrichment yet — enrichment runs on first open
    # (get_conversation_by_id → process_conversation). Cleared once enriched.
    idle_backlog: SkipJsonSchema[Optional[Dict[str, Any]]] = Field(default=None, exclude=True, repr=False)
    deferred: bool = False
    # Stored transcripts waiting for an explicit, budgeted backlog choice.
    processing_deferred: bool = False
    data_protection_level: Optional[str] = None
    folder_id: Optional[str] = Field(default=None, description="ID of the folder this conversation belongs to")
    is_call: Optional[bool] = None
    call_platform: Optional[str] = None
    calendar_event_id: Optional[str] = None
    geolocation_scope: Optional[Literal['owner']] = None
    other_participants_location: Optional[Literal['remote']] = None
    call_id: Optional[str] = Field(default=None, description="Twilio call SID for phone call conversations")

    # Calendar event link - set when conversation overlaps with a Google Calendar event
    calendar_event: Optional[CalendarEventLink] = None

    # Capture-device provenance (optional; absent on legacy conversations).
    client_device_id: Optional[str] = None
    client_platform: Optional[str] = None

    # Preserve raw marker presence and type for the internal ownership check.
    finalization_engine: SkipJsonSchema[Any] = Field(default=None, exclude=True, repr=False)
    finalization_owner_epoch: SkipJsonSchema[Any] = Field(default=None, exclude=True, repr=False)

    # Read projection of the authoritative finalization-job meeting receipt.
    meeting_treatment_eligible: bool = False
    meeting_treatment_reason: Optional[str] = None
    meeting_duration_s: Optional[float] = None
    meeting_dedup_speech_s: Optional[float] = None

    def __init__(self, **data):
        data = display_audio(data)
        raw_segments = data.get('transcript_segments')
        conversation_id = data.get('id')
        if isinstance(raw_segments, list) and conversation_id:
            normalized_segments = []
            for index, raw_segment in enumerate(raw_segments):
                if isinstance(raw_segment, Mapping):
                    segment = dict(raw_segment)
                    if not segment.get('id'):
                        segment['id'] = legacy_conversation_segment_id(conversation_id, index)
                    normalized_segments.append(segment)
                else:
                    normalized_segments.append(raw_segment)
            data['transcript_segments'] = normalized_segments

        super().__init__(**data)
        # Keep the stored source clocks and scopes. Speaker resolution can rewrite them before notes.
        self._speech_evidence = {
            key: data[key]
            for key in (
                'id',
                'owner_uid',
                'is_deleted',
                'v3_owner_deleted',
                'sync_merged_into',
                'device_key',
                'capture_device_key',
                'early_recording_opened',
                'started_at',
                'finished_at',
                'recorded_start',
                'transcript_segments',
                'recording',
                'claims',
                'deleted',
                'deleted_spans',
                'send_blocked_spans',
                'v3_audio_erased',
                'v3_audio_purge_pending',
                'v3_recording_text_erased',
                'v3_text_erased',
                'processing_deferred',
                'v3_claims_transferred_to',
                'v3_recording_ids',
                'v3_derived',
                'external_data',
                'merge_target_job_id',
                'sync_live_target',
                'sync_content_revision',
                'sync_merged_from',
                'record_lane_owner',
                'capture_time_trust',
                'manual_end',
                'client_device_id',
                'pre_pairing_quarantined',
                'home_hidden_reason',
                '_recovery_transcript_decoded',
            )
            if key in data
        }
        # Never merge a stale capture marker back into a processed conversation.
        pending = data.get('task_capture_pending_job_id')
        if isinstance(pending, str) and pending and pending == data.get('finalization_job_id'):
            self._pending_task_capture = pending
        # Update plugins_results based on apps_results
        self.plugins_results = [PluginResult(plugin_id=app.app_id, content=app.content) for app in self.apps_results]
        self.processing_memory_id = self.processing_conversation_id

    @property
    def python_finalization_owned(self) -> bool:
        return python_owns_finalization(
            {field: getattr(self, field) for field in (ENGINE_FIELD, EPOCH_FIELD) if field in self.model_fields_set}
        )

    def get_transcript(self, include_timestamps: bool, people: List[Person] = None, user_name: str = None) -> str:
        # Warn: missing transcript for workflow source, external integration source
        return TranscriptSegment.segments_as_string(
            self.transcript_segments, include_timestamps=include_timestamps, user_name=user_name, people=people
        )

    def get_photos_descriptions(self, include_timestamps: bool = False) -> str:
        return ConversationPhoto.photos_as_string(self.photos, include_timestamps=include_timestamps)

    def get_person_ids(self) -> List[str]:
        if not self.transcript_segments:
            return []
        return list(set(segment.person_id for segment in self.transcript_segments if segment.person_id))

    def as_dict_cleaned_dates(self):
        def convert_datetime_to_iso(obj):
            """Recursively convert datetime objects to ISO format strings"""
            if isinstance(obj, datetime):
                return obj.isoformat()
            elif isinstance(obj, dict):
                return {key: convert_datetime_to_iso(value) for key, value in obj.items()}
            elif isinstance(obj, list):
                return [convert_datetime_to_iso(item) for item in obj]
            else:
                return obj

        conversation_dict = self.model_dump()
        # Convert all datetime objects recursively
        conversation_dict = convert_datetime_to_iso(conversation_dict)
        return conversation_dict


class ConversationListTranscriptEvidence(BaseModel):
    has_owner_speech: bool
    duration_seconds: int = Field(ge=0)
    preview_prefix: Optional[str] = Field(default=None, max_length=161)


class ConversationListRow(Conversation):
    home_list_transcript_evidence: SkipJsonSchema[Optional[ConversationListTranscriptEvidence]] = None
    omit_unloaded_transcript: SkipJsonSchema[bool] = Field(default=False, exclude=True)

    @model_serializer(mode='wrap')
    def _serialize_list_row(self, handler, info):
        data = super()._serialize_match_scores(handler, info)
        if self.home_list_transcript_evidence is None or self.is_locked:
            data.pop('home_list_transcript_evidence', None)
        if not self.is_locked and (self.home_list_transcript_evidence is not None or self.omit_unloaded_transcript):
            data.pop('transcript_segments', None)
            data.pop('transcript_segments_compressed', None)
        return data


class ConversationMutationResponse(BaseModel):
    """Canonical conversation snapshot returned after a user mutation."""

    status: str
    conversation: Conversation


class SetConversationTitleOperation(BaseModel):
    """User-owned title mutation carried by the durable sync endpoint."""

    model_config = {'extra': 'forbid'}

    type: Literal['set_title'] = 'set_title'
    title: str = Field(min_length=1, max_length=256, strict=True)


class SetConversationStarredOperation(BaseModel):
    """User-owned starred mutation carried by the durable sync endpoint."""

    model_config = {'extra': 'forbid'}

    type: Literal['set_starred'] = 'set_starred'
    starred: bool = Field(strict=True)


ConversationSyncOperation = Annotated[
    Union[SetConversationTitleOperation, SetConversationStarredOperation],
    Field(discriminator='type'),
]


class ConversationSyncMutationRequest(BaseModel):
    """One immutable client intent against a known canonical revision."""

    model_config = {'extra': 'forbid'}

    client_mutation_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r'^[A-Za-z0-9][A-Za-z0-9._:-]*$',
        strict=True,
    )
    base_revision: datetime
    operation: ConversationSyncOperation


class ConversationSyncState(BaseModel):
    """Compact canonical projection needed to settle an optimistic mutation."""

    revision: datetime
    title: Optional[str] = None
    starred: bool = False
    folder_id: Optional[str] = None
    visibility: ConversationVisibility = ConversationVisibility.private


class ConversationSyncMutationResponse(BaseModel):
    """Durable response replayed byte-for-byte for one mutation id."""

    status: Literal['ok'] = 'ok'
    client_mutation_id: str
    conversation_id: str
    conversation: ConversationSyncState


class ConversationSyncConflictResponse(BaseModel):
    """Typed immutable conflict recorded for a stale mutation attempt."""

    status: Literal['conflict'] = 'conflict'
    code: Literal['base_revision_mismatch', 'mutation_id_reused', 'revision_unavailable']
    client_mutation_id: str
    conversation_id: str
    conversation: Optional[ConversationSyncState] = None


class CreateConversation(BaseModel):
    content_kind: SkipJsonSchema[Optional[ContentKind]] = None

    @field_validator('content_kind', mode='before')
    @classmethod
    def ignore_client_content_kind(cls, value):
        # Only the server evidence authority may classify a capture. Assignment
        # after validation carries that decision through the existing conversion.
        return None

    capture_timezone: Optional[str] = Field(default=None, max_length=128)
    started_at: datetime
    finished_at: datetime
    transcript_segments: List[TranscriptSegment]
    geolocation: Optional[Geolocation] = None

    photos: List[ConversationPhoto] = []

    source: ConversationSource = ConversationSource.omi
    language: Optional[str] = None

    processing_conversation_id: Optional[str] = None
    calendar_meeting_context: Optional[CalendarMeetingContext] = None

    @field_validator('calendar_meeting_context', mode='before')
    @classmethod
    def discard_client_meeting_provenance(cls, value):
        return CalendarMeetingContext.strip_client_provenance(value)

    @field_validator('external_data', mode='before')
    @classmethod
    def discard_nested_meeting_provenance(cls, value):
        if isinstance(value, dict) and 'calendar_meeting_context' in value:
            return {
                **value,
                'calendar_meeting_context': CalendarMeetingContext.strip_client_provenance(
                    value['calendar_meeting_context']
                ),
            }
        return value

    folder_id: Optional[str] = None
    is_locked: bool = False
    private_cloud_sync_enabled: bool = False

    client_device_id: Optional[str] = None
    client_platform: Optional[str] = None
    # Capture provenance carried through the normal processing write. Keeping
    # this on the create model prevents ID-less uploads from assigning role
    # only after process_conversation has already persisted the row.
    external_data: Optional[Dict] = None

    def get_transcript(self, include_timestamps: bool, people: List[Person] = None, user_name: str = None) -> str:
        return TranscriptSegment.segments_as_string(
            self.transcript_segments, include_timestamps=include_timestamps, user_name=user_name, people=people
        )

    def get_person_ids(self) -> List[str]:
        if not self.transcript_segments:
            return []
        return list(set(segment.person_id for segment in self.transcript_segments if segment.person_id))


class ProcessConversationRequest(BaseModel):
    _has_body_fields: bool = PrivateAttr(default=False)
    _names_only_live_conversation: bool = PrivateAttr(default=False)

    @model_validator(mode='wrap')
    @classmethod
    def capture_body_field_presence(
        cls, value: Any, handler: ModelWrapValidatorHandler['ProcessConversationRequest']
    ) -> 'ProcessConversationRequest':
        request = handler(value)
        if isinstance(value, dict):
            # Validation ignores unknown keys for wire compatibility. They still make the body nonempty.
            request._has_body_fields = bool(value)
            # live_tail travels with a Finish (reliability experiment live_words_cascade) and is not a
            # request to process a recording, so a body that adds only it is still the app's Finish body.
            request._names_only_live_conversation = set(value) <= {'live_conversation_id', 'live_tail'}
        return request

    @property
    def empty_body(self) -> bool:
        return not (self._has_body_fields or self.model_fields_set)

    @property
    def finish_only_body(self) -> bool:
        """The app's Finish body: empty, or only the live window it was showing."""
        return self.empty_body or (
            self._names_only_live_conversation and self.model_fields_set <= {'live_conversation_id', 'live_tail'}
        )

    calendar_meeting_context: Optional[CalendarMeetingContext] = None
    live_conversation_id: Optional[str] = Field(
        default=None, description='Optional live v3 window to Finish when no active recording is found.'
    )
    # Reliability experiment live_words_cascade: the live words the phone was showing for the conversation
    # being ended. Unvalidated on purpose, like client_processing: a malformed one must not 422 an End. It
    # is checked and bounded in utils/conversations/v3/live_tail.py, kept with the stored End only, and
    # read by that conversation's summary prompt and nothing else. Off, it is dropped unread.
    live_tail: SkipJsonSchema[Optional[Any]] = None

    @field_validator('calendar_meeting_context', mode='before')
    @classmethod
    def discard_client_provenance(cls, value):
        return CalendarMeetingContext.strip_client_provenance(value)

    # Unvalidated on purpose: a malformed projection must not 422 a finished recording.
    # Schema, size caps, and transcript-hash binding run in the handler.
    client_processing: Optional[Any] = Field(
        default=None,
        description=(
            "Untrusted client-authored display projection. Accepted as a raw payload "
            "and validated in the handler so a malformed projection cannot 422 a "
            "finished recording. Hash-bound to the persisted transcript. Display only "
            "— never an input to intelligence."
        ),
    )


class ExternalIntegrationCreateConversation(BaseModel):
    content_kind: SkipJsonSchema[Optional[ContentKind]] = None

    @field_validator('content_kind', mode='before')
    @classmethod
    def ignore_client_content_kind(cls, value):
        # Only the server evidence authority may classify a capture. Assignment
        # after validation carries that decision through the existing conversion.
        return None

    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    text: str
    text_source: ExternalIntegrationConversationSource = ExternalIntegrationConversationSource.audio
    text_source_spec: Optional[str] = None
    geolocation: Optional[Geolocation] = None

    source: ConversationSource = ConversationSource.workflow
    language: Optional[str] = None

    # Server-resolved meeting identity for this capture, carried as a field the
    # same way `CreateConversation` carries it. The pre-summarization resolver
    # attaches it here; `_get_conversation_obj` moves it into
    # `external_data['calendar_meeting_context']` on the persisted Conversation,
    # which is the shape every reader already understands. Client input is
    # discarded: only the server resolver may attach a context, so this cannot
    # change which conversations get one.
    calendar_meeting_context: SkipJsonSchema[Optional[CalendarMeetingContext]] = None

    @field_validator('calendar_meeting_context', mode='before')
    @classmethod
    def ignore_client_meeting_context(cls, value):
        return None

    app_id: Optional[str] = None

    client_device_id: Optional[str] = None
    client_platform: Optional[str] = None

    def get_transcript(self, include_timestamps: bool) -> str:
        return self.text

    def get_person_ids(self) -> List[str]:
        return []


class CreateConversationResponse(BaseModel):
    conversation: Conversation
    messages: List[Message] = []


class ConversationFinalizationStatusResponse(BaseModel):
    """Customer-visible projection of one durable finalization job."""

    job_id: str
    status: str
    terminal: bool
    retryable: bool
    attempt_count: int
    task_retry_count: int
    meeting_treatment_eligible: bool = False
    terminal_outcome: Literal['success', 'failure', 'stale', 'unknown'] = 'unknown'
    fanout_status: Literal['pending', 'leased', 'completed', 'fenced', 'unknown'] = 'unknown'


class SetConversationEventsStateRequest(BaseModel):
    events_idx: List[int]
    values: List[bool]

    @model_validator(mode='after')
    def validate_parallel_arrays(self):
        if len(self.events_idx) != len(self.values):
            raise ValueError('events_idx and values must have the same length')
        return self


class SetConversationActionItemsStateRequest(BaseModel):
    items_idx: List[int]
    values: List[bool]

    @model_validator(mode='after')
    def validate_parallel_arrays(self):
        if len(self.items_idx) != len(self.values):
            raise ValueError('items_idx and values must have the same length')
        return self


class BulkAssignSegmentsRequest(BaseModel):
    segment_ids: List[str]
    assign_type: str
    value: Optional[str] = None


class UpdateSegmentTextRequest(BaseModel):
    segment_id: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=10000)


class UpdateSummaryRequest(BaseModel):
    app_id: Optional[str] = None
    content: str = Field(min_length=1, max_length=10000)


class DeleteActionItemRequest(BaseModel):
    description: str
    completed: bool


class UpdateActionItemDescriptionRequest(BaseModel):
    old_description: str
    description: str


class SearchRequest(BaseModel):
    query: str = ''
    page: Optional[int] = 1
    per_page: Optional[int] = 10
    include_discarded: Optional[bool] = True
    start_date: Optional[str] = None  # ISO format datetime string
    end_date: Optional[str] = None  # ISO format datetime string
    speaker_id: Optional[str] = None


class TestPromptRequest(BaseModel):
    prompt: str


class MergeConversationsRequest(BaseModel):
    """Request model for merging multiple conversations."""

    conversation_ids: List[str] = Field(description="IDs of conversations to merge (minimum 2)", min_length=2)
    reprocess: bool = Field(default=True, description="Whether to regenerate summary from merged transcript")


class MergeConversationsResponse(BaseModel):
    """Response model for merge initiation."""

    job_id: str | None = Field(default=None, description="Durable job ID for polling. Absent on older servers.")
    status: str = Field(default="merging", description="Current merge status")
    message: str = Field(default="Merge started", description="Status message")
    warning: Optional[str] = Field(default=None, description="Warning message (e.g., large time gaps)")
    conversation_ids: List[str] = Field(description="All conversation IDs being merged")
    merged_conversation_id: Optional[str] = Field(
        default=None, description="Stable target ID allocated at admission; the worker may not have created it yet"
    )


class MergeJobStatusResponse(BaseModel):
    job_id: str
    state: Literal['queued', 'running', 'completed', 'rolled_back', 'held', 'dead_letter']
    terminal: bool
    outcome: Literal['success', 'rolled_back', 'held', 'failed', 'unknown']
    failure_code: str | None
    source_conversation_ids: list[str]
    merged_conversation_id: str
    updated_at: datetime | None
    settled_at: datetime | None


class SpeakerAnalytics(BaseModel):
    speaker: str  # "You", a person's name, or a "Speaker N" diarization label
    person_id: Optional[str] = None
    is_user: bool = False
    talk_seconds: float
    word_count: int
    words_per_minute: float
    talk_share: float  # fraction of total talk time, 0..1


class ConversationAnalytics(BaseModel):
    conversation_id: str
    total_seconds: float
    total_words: int
    words_per_minute: float
    speaker_count: int
    speakers: List[SpeakerAnalytics] = []


class LiveConversation(BaseModel):
    id: str
    structured: Structured
    started_at: datetime
    finished_at: Optional[datetime]
    created_at: datetime
    status: ConversationStatus
    tile_state: Optional[Literal['live', 'transcribing', 'writing', 'done', 'failed']] = None

    is_locked: SkipJsonSchema[Optional[bool]] = None
    v3_recording_ids: SkipJsonSchema[Optional[List[str]]] = None
    # Reliability experiment end_button_by_device; absent when it is off.
    v3_capture_device_id: SkipJsonSchema[Optional[str]] = None


class ConversationsLiveResponse(BaseModel):
    v3: bool
    conversation: Optional[LiveConversation] = None
