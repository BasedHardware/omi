"""Real sync orchestration: a filtered success settles as silence, without retry/ingest."""

import threading

import pytest

from models.transcript_segment import TranscriptSegment
from tests.unit.test_sync_capture_pipeline import pipeline
from tests.unit.test_sync_cross_job_assignment import conversations
from utils.stt.transcript_admission import admit_segments


@pytest.mark.parametrize(
    'text,dropped',
    [
        ('Caption Credit for Synthetic Person', False),
        ('가상의 문장입니다. 가상의 문장입니다. 가상의 문장입니다.', True),
    ],
)
def test_sync_hallucination_settlement_does_not_retry_or_create_empty_card(pipeline, text, dropped):
    module, store = pipeline
    # The fixture isolates provider/storage leaves; admission is the real authority.
    module.admit_segments = admit_segments
    module.postprocess_words = lambda *_: [TranscriptSegment(text=text, start=0, end=3, is_user=False)]
    response = {'new_memories': set(), 'updated_memories': set()}
    errors, outcome = [], {}
    result = module.process_segment(
        '1700000000.wav', 'synthetic-account', response, threading.Lock(), errors, deferred_outcome=outcome
    )
    assert module.prerecorded.call_count == 1
    assert not errors
    if dropped:
        assert result is False and not conversations(store)
        assert outcome['outcome'].value == 'expected_silence'
        assert not outcome['retryable']
    else:
        assert result is True and len(conversations(store)) == 1
        assert outcome['outcome'].value == 'success'
