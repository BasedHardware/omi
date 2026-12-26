"""Request fields and capture-coverage admission for the from-segments endpoint.

Chunked continuation uploads (chunk_index/chunk_count) are retired. The fields
stay on the wire model so a request that still carries them is validated and
then refused with 409 by the router, as it was while the server mode was off.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import TYPE_CHECKING, Any, Callable, cast

from fastapi import HTTPException
from prometheus_client import Counter
from pydantic import BaseModel, Field, model_validator

from config import deleted_time
from config.deleted_time import Mode, Verdict
from config.refactor_modes import serving_for, shadow_or_serve
from database.deleted_time import scoped_spans
from models.capture_coverage import AdmitResult, CaptureKey, FrameRange
from utils.observability.deleted_time import Site, observe as observe_deleted_time

if TYPE_CHECKING:
    from routers.developer_segments_models import CreateConversationFromTranscriptRequest

logger = logging.getLogger(__name__)
SHADOW = Counter('omi_clients_refactor_shadow_total', 'L5 bounded shadow comparisons', ['check', 'outcome'])
MIN_SEGMENT_SECONDS = 0.1


def observe(check: str, outcome: str) -> None:
    if outcome == 'agree':
        counter = SHADOW.labels(check=check, outcome='agree')
    elif outcome == 'disagree':
        counter = SHADOW.labels(check=check, outcome='disagree')
    else:
        outcome = 'error'
        counter = SHADOW.labels(check=check, outcome='error')
    if outcome != 'agree':
        logger.info('event=refactor_shadow lane=L5 check=%s outcome=%s', check, outcome)
    counter.inc()


class ContinuationFields(BaseModel):
    chunk_index: int | None = Field(default=None, ge=0, le=127)
    chunk_count: int | None = Field(default=None, ge=1, le=128)
    capture_key: CaptureKey | None = None
    capture_segment_ranges: list[FrameRange] | None = Field(default=None, max_length=500)

    @model_validator(mode='after')
    def validate_continuation(self):
        if (self.chunk_index is None) != (self.chunk_count is None):
            raise ValueError('chunk_index and chunk_count must be supplied together')
        if self.chunk_index is not None:
            if (
                not getattr(self, 'client_session_id', None)
                or self.chunk_count is None
                or self.chunk_index >= self.chunk_count
            ):
                raise ValueError('a chunk requires a session and index below chunk_count')
            if getattr(self, 'started_at', None) is None or getattr(self, 'finished_at', None) is None:
                raise ValueError('chunks require fixed recording timestamps')
        if self.capture_segment_ranges is not None:
            if self.capture_key is None or len(self.capture_segment_ranges) != len(
                getattr(self, 'transcript_segments', [])
            ):
                raise ValueError('capture ranges require a key and one range per segment')
            if any(r.end <= r.start for r in self.capture_segment_ranges):
                raise ValueError('capture ranges must be nonempty')
        return self


def repair_segments(
    request: CreateConversationFromTranscriptRequest, client_kind: str
) -> CreateConversationFromTranscriptRequest:
    """Fix the segments the strict check refuses, so one of them cannot hold back a recording.

    On-device clients hold the only copy and resend the same bytes until they are accepted, so a
    refusal here never ends. Speech recognizers time a single word as an instant, and a first word
    can start just before the recording. Text is never changed; a segment without text is dropped.
    """
    counts = dict.fromkeys(('end_not_after_start', 'negative_start', 'empty_text', 'finished_at'), 0)
    kept = []
    for index, segment in enumerate(request.transcript_segments):
        if not segment.text.strip():
            counts['empty_text'] += 1
            continue
        start, end = segment.start, segment.end
        if start < 0:
            counts['negative_start'] += 1
            start = 0.0
        if end <= start:
            counts['end_not_after_start'] += 1
            end = start + MIN_SEGMENT_SECONDS
        if (start, end) != (segment.start, segment.end):
            segment = segment.model_copy(update={'start': start, 'end': end})
        kept.append((index, segment))
    updates: dict[str, Any] = {}
    # With no text left there is nothing to keep: the strict check still refuses the upload.
    if kept:
        updates['transcript_segments'] = [segment for _, segment in kept]
        if request.capture_segment_ranges is not None:
            updates['capture_segment_ranges'] = [request.capture_segment_ranges[index] for index, _ in kept]
    if request.started_at is not None and request.finished_at is not None and request.finished_at <= request.started_at:
        counts['finished_at'] = 1
        updates['finished_at'] = None
    if not any(counts.values()):
        return request
    logger.warning(
        'from_segments_repaired client_kind=%s segments=%d kept=%d %s',
        client_kind,
        len(request.transcript_segments),
        len(kept),
        ' '.join(f'{reason}={count}' for reason, count in counts.items()),
    )
    return request.model_copy(update=updates)


def outside_deleted_time(
    uid: str, request: CreateConversationFromTranscriptRequest
) -> CreateConversationFromTranscriptRequest:
    """Text from a time the account's owner deleted makes no conversation, also not as the replay of a stored one.

    A recording that lies in that time whole gets a 422: the phone and the desktops keep it and ask again, and the
    phone goes on with its other recordings. Of one that runs over the border only the lines outside go on.
    """
    if deleted_time.mode() is not Mode.ON or not request.transcript_segments:
        return request
    try:
        spans = scoped_spans(uid)
    except Exception as error:
        logger.warning('event=from_segments_deleted_time_unread exception_type=%s', type(error).__name__)
        observe_deleted_time(Site.TEXT, None)
        raise HTTPException(
            status_code=503, detail='Deleted time unavailable', headers={'Retry-After': '30'}
        ) from error
    if not spans:
        return request
    started_at = request.started_at or datetime.now(timezone.utc)
    origin = (started_at if started_at.tzinfo else started_at.replace(tzinfo=timezone.utc)).timestamp()
    kept = [
        index
        for index, line in enumerate(request.transcript_segments)
        if deleted_time.judge(spans, origin + line.start, line.end - line.start, trusted=True) is Verdict.KEEP
    ]
    observe_deleted_time(Site.TEXT, Verdict.KEEP if len(kept) == len(request.transcript_segments) else Verdict.HOLD)
    if len(kept) == len(request.transcript_segments):
        return request
    if not kept:
        raise HTTPException(status_code=422, detail='This recording is from a time the account deleted')
    ranges = request.capture_segment_ranges
    return request.model_copy(
        update={
            'transcript_segments': [request.transcript_segments[index] for index in kept],
            'capture_segment_ranges': ranges and [ranges[index] for index in kept],
            # Notes the client made from the whole text.
            'client_processing': None,
        }
    )


def admit_segments(
    uid: str, request: CreateConversationFromTranscriptRequest, response: Callable[..., Any]
) -> tuple[CreateConversationFromTranscriptRequest, Any]:
    """Only exact whole-segment frame proofs can suppress transcript text.

    Partial overlap cannot be split safely without word/frame alignment. Fail
    closed into retained custody in serving mode; shadow always keeps old input.
    """
    flag = 'CAPTURE_COVERAGE_MODE'
    if not shadow_or_serve(flag):
        return request, None
    if request.capture_key is None or request.capture_segment_ranges is None:
        observe('from_segments_coverage_unknown', 'agree')
        return request, None
    try:
        from importlib import import_module

        admit = cast(Callable[..., Any], import_module('utils.capture.coverage').admit)
        result = cast(
            AdmitResult,
            admit(
                uid,
                request.capture_key,
                request.capture_segment_ranges,
                origin='desktop' if request.source == 'desktop' else 'batch',
            ),
        )
    except ImportError:
        observe('from_segments_coverage', 'error')
        if serving_for(flag, uid):
            raise HTTPException(status_code=503, detail='Coverage admission unavailable')
        return request, None
    except Exception:
        observe('from_segments_coverage', 'error')
        if serving_for(flag, uid):
            raise
        return request, None
    observe('from_segments_coverage', 'disagree' if result.covered else 'agree')
    if not serving_for(flag, uid) or not result.covered:
        return request, None
    kept = []
    spans: list[FrameRange] = []
    for segment, span in zip(request.transcript_segments, request.capture_segment_ranges):
        intersections = [r for r in result.covered if r.start < span.end and r.end > span.start]
        if not intersections:
            kept.append(segment)
            spans.append(span)
        elif not any(r.start <= span.start and r.end >= span.end for r in intersections):
            raise HTTPException(status_code=409, detail='Partial frame overlap requires aligned recovery')
    if not kept:
        if not result.covering_conversation_id:
            raise HTTPException(status_code=409, detail='Coverage has no conversation receipt')
        return request, response(id=result.covering_conversation_id, status='completed', discarded=False)
    # A projection digest for the original transcript cannot bind after filtering.
    return (
        request.model_copy(
            update={'transcript_segments': kept, 'capture_segment_ranges': spans, 'client_processing': None}
        ),
        None,
    )
