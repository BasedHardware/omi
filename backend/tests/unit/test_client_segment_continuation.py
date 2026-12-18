import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from models.capture_coverage import AdmitResult, CaptureKey, FrameRange
from routers import developer_segments as intake


class Segment(BaseModel):
    text: str = 'synthetic'
    speaker: int
    start: int
    end: int


class Request(intake.ContinuationFields):
    client_session_id: str | None = None
    started_at: str | None = '2026-01-01T00:00:00Z'
    finished_at: str | None = '2026-01-01T01:00:00Z'
    source: str = 'desktop'
    transcript_segments: list[Segment] = Field(max_length=500)
    client_processing: dict | None = None


def chunk(index=0, count=2, **kwargs):
    return Request(
        client_session_id='session',
        chunk_index=index,
        chunk_count=count,
        transcript_segments=[Segment(speaker=index % 2, start=index, end=index + 1)],
        **kwargs
    )


@pytest.mark.parametrize(
    'overrides',
    [
        {'chunk_index': 2},
        {'chunk_count': None},
        {'client_session_id': None},
        {'started_at': None},
        {'chunk_count': 129},
    ],
)
def test_invalid_chunk_metadata_rejected(overrides):
    with pytest.raises(ValidationError):
        Request.model_validate({**chunk().model_dump(), **overrides})


def test_coverage_shadow_logs_and_serving_suppresses_only_covered_segments(monkeypatch):
    request = chunk().model_copy(
        update={'capture_key': CaptureKey(capture_root='root'), 'capture_segment_ranges': [FrameRange(start=0, end=10)]}
    )
    seen = []

    def admit(owner, key, ranges, *, origin):
        seen.append(origin)
        return AdmitResult(uncovered=[], covered=ranges, covering_conversation_id='existing', basis='frames')

    monkeypatch.setitem(sys.modules, 'utils.capture.coverage', SimpleNamespace(admit=admit))
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'shadow')
    assert intake.admit_segments(uuid4().hex, request, dict) == (request, None)
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    _, result = intake.admit_segments(uuid4().hex, request, dict)
    assert result['id'] == 'existing'
    assert seen == ['desktop', 'desktop']


def test_partial_frame_overlap_retains_custody(monkeypatch):
    request = chunk().model_copy(
        update={'capture_key': CaptureKey(capture_root='root'), 'capture_segment_ranges': [FrameRange(start=0, end=10)]}
    )
    monkeypatch.setitem(
        sys.modules,
        'utils.capture.coverage',
        SimpleNamespace(
            admit=lambda *a, **kw: AdmitResult(
                uncovered=[FrameRange(start=5, end=10)], covered=[FrameRange(start=0, end=5)]
            )
        ),
    )
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    with pytest.raises(HTTPException) as error:
        intake.admit_segments(uuid4().hex, request, dict)
    assert error.value.status_code == 409


def test_shadow_metric_outcomes_are_closed():
    intake.observe('bounded_test', 'unrecognized')
    samples = [sample for metric in intake.SHADOW.collect() for sample in metric.samples]
    outcomes = {sample.labels['outcome'] for sample in samples if sample.labels.get('check') == 'bounded_test'}
    assert outcomes == {'error'}
