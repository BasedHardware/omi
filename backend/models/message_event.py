from typing import Any, List, Optional

from pydantic import BaseModel

from models.chat import Message
from models.conversation import Conversation
from models.transcript_segment import transcript_segment_for_client

# Freemium action constants
FREEMIUM_ACTION_SETUP_ON_DEVICE_STT = "setup_on_device_stt"
FREEMIUM_ACTION_NONE = "none"


class MessageEvent(BaseModel):
    event_type: str

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class AudioCustodyEvent(MessageEvent):
    """Audio-only immutable custody, independent of transcript coverage.

    An absent/unknown source mapping never authorizes release of a device WAL.
    """

    capture_root: str
    channel: str
    frames: List[dict]
    receipt: dict
    client_session_id: Optional[str] = None
    recording_session_id: Optional[str] = None

    def to_json(self):
        wire = super().to_json()
        if self.client_session_id is None:
            wire.pop('client_session_id')
        if self.recording_session_id is None:
            wire.pop('recording_session_id')
        return wire


class ConversationEvent(MessageEvent):
    memory: Conversation
    messages: Optional[List[Message]] = []
    # The recording identity that caused this lifecycle event.  It is optional
    # for older producers, but identified listen sessions must propagate it so
    # clients never infer ownership from the WebSocket that delivered the event.
    recording_session_id: Optional[str] = None
    # Versioned recording-session envelope. These are additive so older
    # producers and clients retain their existing compatibility path.
    conversation_id: Optional[str] = None
    lifecycle_version: Optional[int] = None
    lifecycle_phase: Optional[str] = None
    lifecycle_sequence: Optional[int] = None

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class NewConversationCreated(MessageEvent):
    processing_memory_id: Optional[str] = None
    memory_id: Optional[str] = None
    message_ids: Optional[List[str]] = []
    memory: Conversation
    messages: Optional[List[Message]] = []

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class NewProcessingConversationCreated(MessageEvent):
    processing_memory_id: Optional[str] = None
    memory_id: Optional[str] = None

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class ProcessingConversationStatusChanged(MessageEvent):
    processing_memory_id: Optional[str] = None
    processing_memory_status: Optional[str] = None
    memory_id: Optional[str] = None

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class MemoryBackwardSycnedEvent(MessageEvent):
    name: Optional[str] = None

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class MessageServiceStatusEvent(MessageEvent):
    event_type: str = "service_status"
    status: str
    status_text: Optional[str] = None
    outcome: Optional[str] = None
    provider: Optional[str] = None
    retryable: Optional[bool] = None
    reason: Optional[str] = None
    retry_after: Optional[int] = None

    # Echo the socket's negotiated text keepalive version only on ready.
    idle_heartbeat: Optional[str] = None
    # Additive capability: absent on old servers means live-only on new clients.
    mobile_standard_batch: Optional[bool] = None
    # Explicit server custody mode; provider-less deferred streams are not batch-only.
    server_batch_only: Optional[bool] = None
    # Mobile local-preview lane: journal ALL pendant audio for batch (visible or
    # not) and render the on-device preview. Absent means today's live transcript.
    local_preview: Optional[bool] = None
    live_words_fallback: Optional[bool] = None
    # Seconds without speech after which the phone may declare a silence end
    # of the recording. Absent means the phone sends no silence end.
    end_silence_seconds: Optional[int] = None

    def to_json(self):
        # The outcome fields are an additive terminal-failure contract, not
        # nullable noise on legacy ready and initiating status events.
        j = self.model_dump(mode="json", exclude_none=True)
        j["type"] = self.event_type
        del j["event_type"]
        return j


class ConversationSessionEvent(MessageEvent):
    event_type: str = "conversation_session"
    conversation_id: str
    status: str = "in_progress"
    recording_session_id: Optional[str] = None
    lifecycle_version: Optional[int] = None
    lifecycle_phase: Optional[str] = None
    lifecycle_sequence: Optional[int] = None

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class PingEvent(MessageEvent):
    event_type: str = "ping"

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class LastConversationEvent(MessageEvent):
    event_type: str = "last_memory"
    memory_id: str

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class TranslationEvent(MessageEvent):
    event_type: str = "translating"
    segments: List[dict[str, Any]] = []

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        # Callers pass stored segment dicts; storage-only placement evidence stays server-side.
        j["segments"] = [transcript_segment_for_client(segment) for segment in j.get("segments") or []]
        return j


class PhotoProcessingEvent(MessageEvent):
    event_type: str = "photo_processing"
    temp_id: str
    photo_id: str

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class PhotoDescribedEvent(MessageEvent):
    event_type: str = "photo_described"
    photo_id: str
    description: str
    discarded: bool

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class SpeakerLabelSuggestionEvent(MessageEvent):
    event_type: str = "speaker_label_suggestion"
    speaker_id: int
    person_id: str
    person_name: str
    segment_id: str
    is_user: bool = False
    # Set only with an empty person_id: a pinned person this voice nearly matched (a question, never a label).
    suggested_person_id: Optional[str] = None
    retracted: bool = False

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        if j.get("suggested_person_id") is None:
            j.pop("suggested_person_id", None)
        if not self.retracted:
            j.pop("retracted", None)
        return j


class SttCapLiveHeldEvent(MessageEvent):
    """Session-scoped UI receipt. Seconds count only durably held live PCM."""

    event_type: str = "stt_cap_live_held"
    session_id: str
    held_seconds: int
    paused: bool
    reset_at: int

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class FreemiumThresholdReachedEvent(MessageEvent):
    event_type: str = "freemium_threshold_reached"
    remaining_seconds: int
    action: str

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class SegmentsDeletedEvent(MessageEvent):
    event_type: str = "segments_deleted"
    segment_ids: List[str]

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = self.event_type
        del j["event_type"]
        return j


class ProactiveMessageEvent(MessageEvent):
    event_type: str = "proactive_message"
    app_id: str
    title: str
    message: str
    conversation_id: Optional[str] = None

    def to_json(self):
        j = self.model_dump(mode="json", exclude_none=True)
        j["type"] = self.event_type
        del j["event_type"]
        return j


class ProactivityV2Event(MessageEvent):
    """Identity-only wakeup; clients fetch authenticated feed content."""

    event_type: str = "proactivity_v2"
    item_id: str
    target_kind: str
    target_id: str

    def to_json(self):
        j = self.model_dump(mode="json")
        j["type"] = j.pop("event_type")
        return j
