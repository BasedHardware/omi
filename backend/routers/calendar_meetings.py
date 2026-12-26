import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from google.api_core.exceptions import Aborted, DeadlineExceeded, InvalidArgument, ServiceUnavailable
from pydantic import BaseModel, Field, ValidationError, field_validator

import database.calendar_meetings as calendar_db
from database.firestore_transaction_retry import FirestoreContentionExhausted, is_expired_transaction
from models.calendar_context import CalendarMeetingContext, MeetingParticipant, MeetingParticipantSources
from utils.other import endpoints as auth
from utils.request_validation import CalendarMeetingsLimit

logger = logging.getLogger(__name__)

router = APIRouter()


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


class StoreMeetingRequest(BaseModel):
    """Request to store/update a calendar meeting"""

    calendar_event_id: str = Field(
        min_length=1, description="External calendar system ID (macOS/Google/Outlook event ID)"
    )
    calendar_source: str = Field(
        min_length=1, description="Source: 'macos_calendar', 'google_calendar', 'outlook_calendar'"
    )
    title: str = Field(description="Meeting title")
    start_time: datetime = Field(description="Meeting start time")
    end_time: datetime = Field(description="Meeting end time")
    platform: Optional[str] = Field(default=None, description="Platform: 'Zoom', 'Teams', 'Google Meet', etc.")
    meeting_link: Optional[str] = Field(default=None, description="URL to join the meeting")
    participants: List[MeetingParticipant] = Field(default_factory=list, description="Meeting participants")
    notes: Optional[str] = Field(default=None, description="Meeting notes/description")
    participant_sources: Optional[MeetingParticipantSources] = None

    @field_validator('participant_sources', mode='before')
    @classmethod
    def discard_client_provenance(cls, value):
        return None

    @field_validator('calendar_event_id', 'calendar_source', mode='before')
    @classmethod
    def strip_id_fields(cls, value):
        # Blank/whitespace-only ids must fail validation (min_length=1)
        # instead of reaching create_meeting and 500ing; the stored value is
        # the stripped one, so it matches the natural-key lookup.
        return value.strip() if isinstance(value, str) else value


class StoreMeetingResponse(BaseModel):
    """Response after storing a meeting"""

    meeting_id: str = Field(description="Firestore document ID for this meeting")
    calendar_event_id: str
    message: str = "Meeting stored successfully"


@router.post('/v1/calendar/meetings', response_model=StoreMeetingResponse, tags=['calendar'])
def store_calendar_meeting(
    request: StoreMeetingRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Store or update a calendar meeting in Firestore.
    If a meeting with the same calendar_event_id and calendar_source exists, it will be updated.
    """
    start_utc, end_utc = _to_utc(request.start_time), _to_utc(request.end_time)
    if end_utc <= start_utc:
        raise HTTPException(status_code=422, detail="end_time must be after start_time")
    duration_minutes = int((end_utc - start_utc).total_seconds() / 60)
    meeting_context = CalendarMeetingContext(
        calendar_event_id=request.calendar_event_id,
        title=request.title,
        participants=request.participants,
        platform=request.platform,
        meeting_link=request.meeting_link,
        start_time=start_utc,
        duration_minutes=duration_minutes,
        notes=request.notes,
        calendar_source=request.calendar_source,
        participant_sources=request.participant_sources,
    )
    meeting_dict = meeting_context.model_dump()
    meeting_dict['end_time'] = end_utc
    # An event the device dropped and later restored is live again.
    meeting_dict['removed_at'] = None
    try:
        existing_meeting_id = calendar_db.get_meeting_id_by_calendar_event(
            uid, request.calendar_event_id, request.calendar_source
        )
        if existing_meeting_id:
            calendar_db.update_meeting(uid, existing_meeting_id, meeting_dict)
            meeting_id = existing_meeting_id
        else:
            meeting_id = calendar_db.create_meeting(uid, meeting_dict)
    except ValueError as exc:
        # A bad id (blank, non-string, malformed) is a client error, not a 500.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (Aborted, DeadlineExceeded, FirestoreContentionExhausted, InvalidArgument, ServiceUnavailable) as exc:
        if isinstance(exc, InvalidArgument) and not is_expired_transaction(exc):
            raise
        raise HTTPException(
            status_code=503,
            detail="Calendar meeting storage is temporarily unavailable. Retry with the same event ID and source.",
            headers={'Retry-After': '1'},
        ) from exc
    return StoreMeetingResponse(meeting_id=meeting_id, calendar_event_id=request.calendar_event_id)


DEVICE_CALENDAR_SOURCES = frozenset({'ios_calendar', 'android_calendar'})
_RECONCILE_MAX_WINDOW = timedelta(days=31)


class ReconcileDeviceMeetingsRequest(BaseModel):
    """The device's complete event-ID snapshot for one sync window."""

    calendar_source: str
    window_start: datetime
    window_end: datetime
    live_event_ids: List[str] = Field(default_factory=list, max_length=5000)

    @field_validator('calendar_source', mode='before')
    @classmethod
    def strip_calendar_source(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator('live_event_ids', mode='before')
    @classmethod
    def strip_live_event_ids(cls, value):
        # Stored event ids are stripped at write time; a padded live id must
        # still match, or reconcile would tombstone a meeting the device has.
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value


class ReconcileDeviceMeetingsResponse(BaseModel):
    removed: int


@router.post('/v1/calendar/meetings/reconcile', response_model=ReconcileDeviceMeetingsResponse, tags=['calendar'])
def reconcile_device_calendar_meetings(
    request: ReconcileDeviceMeetingsRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    """Tombstone future device-calendar meetings the phone no longer has (deleted, canceled or deselected).

    Only future meetings are touched, so past meetings linked to conversations stay as they were.
    """
    if request.calendar_source not in DEVICE_CALENDAR_SOURCES:
        raise HTTPException(status_code=422, detail="calendar_source must be a device calendar")
    now = datetime.now(timezone.utc)
    start = max(_to_utc(request.window_start), now)
    end = min(_to_utc(request.window_end), now + _RECONCILE_MAX_WINDOW)
    if end <= start:
        return ReconcileDeviceMeetingsResponse(removed=0)
    removed = calendar_db.mark_device_meetings_removed(
        uid, request.calendar_source, start, end, set(request.live_event_ids), now
    )
    return ReconcileDeviceMeetingsResponse(removed=removed)


@router.get('/v1/calendar/meetings/{meeting_id}', response_model=CalendarMeetingContext, tags=['calendar'])
def get_calendar_meeting(
    meeting_id: str,
    uid: str = Depends(auth.get_current_user_uid),
):
    """Get a calendar meeting by its Firestore document ID"""
    try:
        meeting = calendar_db.get_meeting(uid, meeting_id)
    except ValueError:
        # A malformed id (empty, '/', NUL, overlong) is rejected by clean_id;
        # that is a bad lookup, not a server error.
        raise HTTPException(status_code=404, detail="Meeting not found")

    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    try:
        return CalendarMeetingContext(**meeting).without_tile_provenance()
    except ValidationError as exc:
        # A malformed/legacy stored meeting cannot be rendered; treat it as unavailable
        # (the list endpoint already skips such records) rather than 500 the request. Log a
        # safe id plus the exception type only: a ValidationError's str() renders sensitive
        # field input like the meeting title, participant emails, link, or notes.
        logger.warning(
            'Malformed calendar meeting for uid=%s event_id=%s: %s',
            uid,
            meeting.get('calendar_event_id'),
            type(exc).__name__,
        )
        raise HTTPException(status_code=404, detail="Meeting not found")


@router.get('/v1/calendar/meetings', response_model=List[CalendarMeetingContext], tags=['calendar'])
def list_calendar_meetings(
    uid: str = Depends(auth.get_current_user_uid),
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    limit: CalendarMeetingsLimit = 50,
):
    """List calendar meetings within a date range"""
    meetings = calendar_db.list_meetings(uid, start_date=start_date, end_date=end_date, limit=limit)
    meetings = [meeting for meeting in meetings if not meeting.get('removed_at')]
    # Skip any malformed stored meeting rather than 500 the whole list, so one bad
    # record cannot hide every other meeting the user has. Log a safe identifier plus
    # the exception class only: a ValidationError's str() renders the field input_value,
    # which for a meeting can be sensitive (title, participant emails, link, notes).
    contexts = CalendarMeetingContext.from_records(
        meetings,
        on_error=lambda record, exc: logger.warning(
            'Skipping malformed calendar meeting for uid=%s event_id=%s: %s',
            uid,
            record.get('calendar_event_id'),
            type(exc).__name__,
        ),
    )

    return [context.without_tile_provenance() for context in contexts]
