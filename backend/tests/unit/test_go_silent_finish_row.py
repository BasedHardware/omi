"""A silent Finish that Go publishes becomes the "No speech detected" row on Home.

``TestFinishMatchesPython`` in backend-go holds Go to the ``expected`` fields of the same fixture.
"""

from datetime import datetime
import json
from pathlib import Path

import pytest

from utils.conversations.v3 import silent_finish

FIXTURE = Path(__file__).parents[3] / 'backend-go/internal/batchcompare/testdata/record/finish.json'
DATA = json.loads(FIXTURE.read_text())
SILENT = [case for case in DATA['cases'] if case['silent'] and case['expected'].get('v3_manual_end')]


def _times(value):
    if isinstance(value, dict):
        return {
            key: datetime.fromisoformat(item) if key in ('started_at', 'finished_at') else _times(item)
            for key, item in value.items()
        }
    return value


@pytest.mark.parametrize('case', SILENT, ids=lambda case: case['name'])
def test_a_silent_finish_from_go_shows_no_speech_detected(case):
    # What Go's record write adds beside the Finish fields when no part had a word.
    written = {
        'sync_batch_session_revision': 1,
        'transcript_segments': [],
        'has_content': False,
        'record_transcription_empty': {'outcome': 'no_recoverable_speech'},
    }
    row = _times({**DATA['base'], **case['fields'], **case['expected'], **written})
    [card] = silent_finish.rows_for_sources('owner', {row['id']: row}, {}, [])
    assert card['structured']['title'] == 'No speech detected'
    assert not card['home_hidden'] and not card['discarded'] and card['v3_recording_ids'] == [row['id']]


def test_the_fixture_covers_each_kind_of_silent_finish():
    assert {case['name'] for case in SILENT} >= {'stop-ready-silent', 'record-ready-silent', 'window-ready-silent'}
