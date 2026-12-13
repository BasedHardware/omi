"""Request fields and capture-coverage admission for the from-segments endpoint.

Chunked continuation uploads (chunk_index/chunk_count) are retired. The fields
stay on the wire model so a request that still carries them is validated and
then refused with 409 by the router, as it was while the server mode was off.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, cast

from fastapi import HTTPException
from prometheus_client import Counter
from pydantic import BaseModel, Field, model_validator

from config.refactor_modes import serving_for, shadow_or_serve
from models.capture_coverage import AdmitResult, CaptureKey, FrameRange

if TYPE_CHECKING:
    from routers.developer_segments_models import CreateConversationFromTranscriptRequest

logger = logging.getLogger(__name__)
SHADOW = Counter('omi_clients_refactor_shadow_total', 'L5 bounded shadow comparisons', ['check', 'outcome'])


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
