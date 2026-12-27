"""Run from backend with python -m tests.unit.test_segment_page_cpu for paired CPU measurements."""

import gzip
import random
import statistics
import time
from unittest.mock import patch

from pydantic import TypeAdapter
from starlette.responses import JSONResponse

from models import transcript_segment
from models.conversation import Conversation, ConversationListRow

_PAGE = TypeAdapter(list[Conversation])


def _page(size):
    rng = random.Random(12)
    return [
        dict(
            id=str(i),
            created_at='2026-01-01T00:00:00Z',
            started_at=None,
            finished_at=None,
            structured={},
            discarded=i % 7 == 0,
            transcript_segments=[
                dict(
                    text='¡café 東京 😊 ' + rng.randbytes(28).hex(),
                    start=j * 0.21,
                    end=j + 0.3,
                    is_user=j % 2 == 0,
                    speaker='SPEAKER_01',
                    id=f'{i}-{j}',
                    **(dict(original_text='old', audio_capture_start=1.0) if j % 4 == 0 else {}),
                )
                for j in range(30)
            ],
        )
        for i in range(size)
    ]


def _encode(rows, mode):
    if mode == 'developer':
        rows = [Conversation.model_validate(x) for x in rows if not x.get('is_locked')]
    if mode == 'negotiated':
        body = JSONResponse([ConversationListRow(**x).model_dump(mode='json') for x in rows]).body
    else:
        body = _PAGE.dump_json(_PAGE.validate_python(rows, from_attributes=True), by_alias=True)
    return body, gzip.compress(body, compresslevel=6, mtime=1)


def test_page_bytes():
    rows = _page(3)
    rows[1].update(is_locked=True, transcript_segments=[])
    segments = rows[0]['transcript_segments']
    segments[0].pop('id')
    segments[1].update(person_id='p', speaker_match_source='match', audio_alignment='unknown')
    segments[2].update(speaker_label_source='manual', audio_capture_run=0, voice_candidates=[], recurring_voice_id='v')
    rows[2].pop('transcript_segments')
    for mode in ('home', 'developer', 'negotiated'):
        with patch.object(transcript_segment, '_FAST_PROJECTION', False):
            baseline = _encode(rows, mode)
        with patch.object(transcript_segment, '_FAST_PROJECTION', True):
            assert _encode(rows, mode) == baseline
        assert b'audio_capture_start' not in baseline[0]


if __name__ == '__main__':
    for size in (50, 100):
        page = _page(size)
        for route in ('home', 'developer', 'negotiated'):
            samples = {False: [], True: []}
            with patch.object(transcript_segment, '_FAST_PROJECTION', False):
                expected = _encode(page, route)
            for iteration in range(16):
                for enabled in (False, True) if iteration % 2 else (True, False):
                    with patch.object(transcript_segment, '_FAST_PROJECTION', enabled):
                        start = time.process_time_ns()
                        actual = _encode(page, route)
                        samples[enabled].append((time.process_time_ns() - start) / 1e6)
                        assert actual == expected
            print(size, route, len(expected[0]), *(round(statistics.median(s), 2) for s in samples.values()))
