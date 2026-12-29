"""The builder selects unclaimed sync lines and preserves existing ownership."""

from copy import deepcopy
from datetime import timedelta
from unittest.mock import Mock

import pytest

from tests.unit.test_conversations_v3_sync_repeats import LIVE_LINE, T0, copy, live
from utils.conversations import recording_intervals as intervals
from utils.conversations.v3 import Conflict, outline


@pytest.mark.parametrize('case', ['derive', 'claims', 'cut', 'blocked', 'live', 'batch', 'encoded'])
def test_out_of_scope(monkeypatch, case):
    row = copy((0, 5, LIVE_LINE))
    existing = {}
    if case == 'claims':
        row['claims'] = [{'conversation_id': 'card'}]
    elif case in ('cut', 'blocked'):
        row['deleted_spans' if case == 'cut' else 'send_blocked_spans'] = [{'start': T0, 'end': T0}]
    elif case == 'live':
        row = live((0, 5, LIVE_LINE))
    elif case == 'batch':
        row = copy((0, 5, LIVE_LINE), scope='final:batch:unit', record_lane_owner='batch_live_v1', recording=True)
    elif case == 'encoded':
        row.update(transcript_segments=b'encoded', sync_content_revision=1)
    original = deepcopy(row)
    read = Mock(return_value=None)
    monkeypatch.setattr(intervals, 'evidence', read)
    intervals.builder_evidence('owner', [row], existing, {row['id']: row}, derive=case == 'derive')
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
    _, held = intervals.builder_evidence('owner', [row], {}, {row['id']: row}, derive=False)
    assert held == ({row['id']} if mark is None else set())
    if mark is not None:
        assert bool(row['transcript_segments']) == (label != 'later')
    counter.labels.assert_called_once_with(label)


def test_settling_input_waits_but_other_sync_input_still_fences(monkeypatch):
    def recheck(*args, versions, **kwargs):
        versions['near'] = {}
        return {}

    read = Mock(side_effect=recheck)
    monkeypatch.setattr(intervals, 'evidence', read)
    rows = {'held': {'_v3_evidence': {}, outline.SETTLE_UNTIL: T0}}
    intervals.check_builder_evidence('owner', rows, None, None)
    read.assert_not_called()
    rows['ready'] = {'_v3_evidence': {'near': {'source': T0}}}
    with pytest.raises(Conflict, match='^source_changed$'):
        intervals.check_builder_evidence('owner', rows, None, None)
    read.assert_called_once()


@pytest.mark.parametrize('claim', [None, {}, {'start': T0}, {'start': T0, 'end': T0}])
def test_linked_input_keeps_owned_speech_out_of_prompt(monkeypatch, claim):
    row = copy((0, 5, LIVE_LINE))
    if claim is not None:
        row['claims'] = [dict(claim, conversation_id='card')]
    existing = {'card': {'v3_recording_ids': [row['id']], '_v3_created': T0 + timedelta(minutes=1)}}
    if claim and claim.get('end'):
        existing['card']['transcript_segments'] = deepcopy(row['transcript_segments'])
    sources = intervals.Sources(Mock(), None)
    sources['live'] = live((0, 5, LIVE_LINE), deleted_spans=[{'start': T0, 'end': T0, 'conversation_id': 'old'}])
    sources.records['old'] = {'erases_voice_samples': True, 'accepted': T0}
    monkeypatch.setattr(intervals, 'evidence', lambda *a, **kw: sources)
    intervals.builder_evidence('owner', [row], existing, {row['id']: row}, derive=False)
    if claim is None:
        assert not row['transcript_segments']
    else:
        [line] = row['transcript_segments']
        assert line['text'] == LIVE_LINE
        _, hidden = intervals.selection(row, sources, existing=existing)
        assert intervals.line_key(line) in hidden


@pytest.mark.parametrize('owner', ['absent', 'other_card', 'other_line', 'same_line', 'no_id'])
def test_bounded_claim_needs_published_line(monkeypatch, owner):
    row = copy((0, 5, LIVE_LINE))
    row['claims'] = [{'start': T0, 'end': T0 + timedelta(seconds=5), 'conversation_id': 'card'}]
    if owner == 'no_id':
        row['transcript_segments'][0].pop('id')
    segment = deepcopy(row['transcript_segments'][0])
    if owner == 'other_line':
        segment['id'] = 'another'
    existing = {'other' if owner == 'other_card' else 'card': {'transcript_segments': [segment]}}
    sources = intervals.Sources(Mock(), None)
    sources['live'] = live((0, 5, LIVE_LINE), deleted_spans=[{'start': T0, 'end': T0, 'conversation_id': 'old'}])
    sources.records['old'] = {'erases_voice_samples': True}
    monkeypatch.setattr(intervals, 'evidence', lambda *a, **kw: sources)
    intervals.builder_evidence('owner', [row], {} if owner == 'absent' else existing, {row['id']: row}, derive=False)
    assert bool(row['transcript_segments']) == (owner in ('same_line', 'no_id'))
