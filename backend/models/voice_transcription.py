"""Response bodies of the voice message transcription route. Their field names are read by released apps."""

from typing import Optional

from pydantic import BaseModel

from models.transcription_wire import TranscriptionOutcome as WireTranscriptionOutcome


class VoiceMessageTranscriptionResponse(BaseModel):
    transcript: str
    language: Optional[str] = None
    stt_provider: Optional[str] = None
    stt_model: Optional[str] = None
    # Wire vocabulary frozen by the released app-client contract; internal-only
    # outcome values map onto their public counterpart (models/transcription_wire).
    outcome: Optional[WireTranscriptionOutcome] = None


class TranscriptionErrorDetail(BaseModel):
    error: str
    outcome: WireTranscriptionOutcome
    provider: str
    retryable: bool
    message: str


class TranscriptionErrorResponse(BaseModel):
    detail: TranscriptionErrorDetail
