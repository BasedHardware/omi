"""Only decoded, unowned sync speech may change before the builder groups it."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from tests.unit.test_conversations_v3_sync_repeats import LIVE_LINE, T0, copy, live
from utils.conversations import recording_intervals as intervals
from utils.conversations.v3 import Conflict, outline


@pytest.mark.parametrize('case', ['derive', 'claims', 'cut', 'blocked', 'linked', 'live', 'batch', 'encoded'])
def test_out_of_scope(monkeypatch, case):
    row = copy((0, 5, LIVE_LINE))
    existing = {}
    if case == 'claims':
        row['claims'] = [{'conversation_id': 'card'}]
    elif case in ('cut', 'blocked'):
        row['deleted_spans' if case == 'cut' else 'send_blocked_spans'] = [{'start': T0, 'end': T0}]
    elif case == 'linked':
        existing['card'] = {'v3_recording_ids': [row['id']]}
    elif case == 'live':
        row = live((0, 5, LIVE_LINE))
    elif case == 'batch':
        row = copy((0, 5, LIVE_LINE), scope='final:batch:unit', record_lane_owner='batch_live_v1', recording=True)
    elif case == 'encoded':
        row.update(transcript_segments=b'encoded', sync_content_revision=1)
    original = deepcopy(row)
    read = Mock(return_value=None)
    monkeypatch.setattr(intervals, 'evidence', read)
    intervals.builder_evidence('owner', [row], existing, derive=case == 'derive')
    intervals.check_builder_evidence('owner', {'id': row}, None, None)
    assert row == original and read.call_count == 1


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize(
    'mark,label',
    [
        ({'erases_voice_samples': True}, 'later'),
        ({}, 'unknown_actor'),
        ({'erases_voice_samples': 1}, 'unknown_actor'),
        ({'erases_voice_samples': True, 'erased_with': 'other'}, 'merge'),
        (None, 'unavailable'),
    ],
)
def test_point_cut(monkeypatch, field, mark, label):
    row = copy((0, 5, LIVE_LINE))
    source = live((0, 5, LIVE_LINE), **{field: [{'start': T0, 'end': T0, 'conversation_id': 'card'}]})
    sources = intervals.Sources(Mock(), None)
    sources['live'] = source
    sources.records['card'] = mark
    monkeypatch.setattr(intervals, 'evidence', lambda *a, **kw: sources)
    counter = Mock()
    monkeypatch.setattr(intervals, 'DECISIONS', counter)
    if mark is None:
        with pytest.raises(Conflict, match='^copy_evidence_unavailable$'):
            intervals.builder_evidence('owner', [row], {}, derive=False)
    else:
        intervals.builder_evidence('owner', [row], {}, derive=False)
        assert bool(row['transcript_segments']) == (label != 'later')
    counter.labels.assert_called_once_with(label)


def test_settling_input_waits_but_other_sync_input_still_fences(monkeypatch):
    read = Mock(return_value={})
    monkeypatch.setattr(intervals, 'evidence', read)
    rows = {'held': {'_v3_evidence': {}, outline.SETTLE_UNTIL: T0}}
    intervals.check_builder_evidence('owner', rows, None, None)
    read.assert_not_called()
    rows['ready'] = {'_v3_evidence': {('deleted_spans', 'source'): T0}}
    with pytest.raises(Conflict, match='^source_changed$'):
        intervals.check_builder_evidence('owner', rows, None, None)
    read.assert_called_once()
