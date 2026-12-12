"""Client-visible sync job response shapes shared by both dispatch protocols."""

import re
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, Field
from utils.sync.lanes import SyncLane


class FrameProcessingRange(BaseModel):
    capture_root: str
    clock_epoch: int
    start: int
    end: int
    status: Literal['text', 'empty']


class SyncLocalFilesResultResponse(BaseModel):
    new_memories: list[str] = Field(default_factory=list)
    updated_memories: list[str] = Field(default_factory=list)
    failed_segments: int = 0
    total_segments: int = 0
    errors: list[str] = Field(default_factory=list)
    held_audio: bool | None = None
    speech_detected_no_text: bool | None = None
    frame_outcomes_v1: list[FrameProcessingRange] | None = None


class SyncJobStartResponse(BaseModel):
    job_id: str
    status: str
    total_files: int
    total_segments: int
    poll_after_ms: int
    lane: str = SyncLane.FRESH.value


class SyncJobStatusResponse(BaseModel):
    job_id: str
    status: str
    total_files: int = 0
    total_segments: int = 0
    processed_segments: int = 0
    successful_segments: int = 0
    failed_segments: int = 0
    result: SyncLocalFilesResultResponse | None = None
    error: str | None = None
    lane: str = SyncLane.FRESH.value
    reason_code: str | None = None
    retry_after: int | None = None
    recording_age_seconds: int | None = None
    poll_after_ms: int | None = None


class SyncReceiptsWaitRequest(BaseModel):
    job_ids: list[Annotated[str, Field(min_length=1, max_length=128, pattern=r'^[a-zA-Z0-9_-]+$')]] = Field(
        min_length=1, max_length=16
    )

    # New clients declare that unattended jobs are also polled at least once per minute.
    polls_waiting_jobs: bool = False

    def has_poll_backstop(self, app_version: str | None) -> bool:
        if self.polls_waiting_jobs:
            return True
        # The 1.0.600 train straddled the transition from wait-only to
        # wait + paced GET. 1.0.601 and later releases contain the backstop but predate the bit.
        version = re.fullmatch(r'([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(?:\+[0-9]{1,12})?', app_version or '')
        return version is not None and tuple(map(int, version.groups())) >= (1, 0, 601)


class SyncReceiptsWaitResponse(BaseModel):
    receipts: list[SyncJobStatusResponse]
    # These handles require the existing, individually paced recovery path.
    fallback: list[str]


class SyncCaptureManifestFile(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    sha256: str = Field(pattern=r'^[0-9a-fA-F]{64}$')


class SyncCaptureManifestRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=128)
    files: List[SyncCaptureManifestFile] = Field(min_length=1, max_length=20)


class SyncCaptureManifestResponse(BaseModel):
    manifest: str


class SyncCaptureEndRequest(BaseModel):
    """The phone's statement that a recording ended. Times are device-clock epoch seconds."""

    recording_session_id: str = Field(min_length=1, max_length=128)
    end_type: Literal['user_initiated', 'silence_backstop', 'disconnect']
    # None when the phone's VAD never scored speech in this recording.
    last_speech_at: Optional[float] = Field(default=None, gt=0)
    end_decided_at: float = Field(gt=0)
    sent_at: float = Field(gt=0)
    pending_wals: int = Field(ge=0, le=100000)


class SyncCaptureEndResponse(BaseModel):
    accepted: bool
    retry: bool = False


class SyncUploadHoldReleaseResponse(BaseModel):
    accepted: bool


class SyncJobCancelResponse(BaseModel):
    """Owner deletion of an uploaded recording's server job (``DELETE /v2/sync-local-files/{job_id}``).

    ``cancelled``: nothing will transcribe; ``erasure`` says whether every server copy is gone yet
    (``pending`` is resumed by calling again). ``already_processed``: a transcript exists; delete those
    conversations instead. ``not_found``: nothing on the server for this owner and handle.
    """

    job_id: str
    outcome: Literal['cancelled', 'already_processed', 'not_found']
    erasure: Literal['complete', 'pending'] | None = None
    conversation_ids: list[str] = Field(default_factory=list)
