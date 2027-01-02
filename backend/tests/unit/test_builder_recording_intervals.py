"""The builder selects unclaimed sync lines and preserves existing ownership."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Aborted, RetryError, ServiceUnavailable

from tests.unit.test_conversations_v3_sync_repeats import LIVE_LINE, T0, copy, live
from utils.conversations import recording_intervals as intervals
from utils.conversations.v3 import Conflict, UnlockedPage, outline, service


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
    row = copy((0, 5, LIVE_LINE), v3_pending=True, v3_pending_since=datetime.now(timezone.utc))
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


def test_fallback_keeps_published_and_outside_lines_in_prompt(monkeypatch):
    outside = 'The garden is blooming this spring.'
    claim = {'start': T0, 'end': T0 + timedelta(seconds=5), 'conversation_id': 'card'}
    good = copy((0, 5, LIVE_LINE), (10, 15, outside), claims=[claim])
    other = dict(copy((0, 5, LIVE_LINE), started=T0 + timedelta(hours=5)), id='other')
    rows = {'copy': good, 'other': other}
    existing = {'card': {'_v3_created': T0, 'transcript_segments': good['transcript_segments'][:1]}}
    client = Mock()
    monkeypatch.setattr(intervals, 'get_firestore_client', lambda: client)
    coll = client.collection.return_value.document.return_value.collection.return_value
    source = Mock(id='live', update_time=T0)
    source.to_dict.return_value = live((0, 5, LIVE_LINE), deleted_spans=[dict(claim, conversation_id='old')])
    # A missing source inside the page window falls outside both individual recordings.
    bad = Mock(id='bad')
    middle = T0 + timedelta(hours=2)
    bad.to_dict.return_value = live(started=middle, deleted_spans=[dict(claim, start=middle, end=middle)])
    coll.where.return_value.select.return_value.limit.return_value.stream.return_value = [source, bad]
    client.get_all.return_value = [source]
    marker = coll.parent.collection.return_value.document.return_value.get.return_value
    marker.to_dict.return_value = {'erases_voice_samples': True}
    marker.create_time = T0 + timedelta(minutes=1)
    eligible = list(rows.values())
    copies, held = intervals.builder_evidence('owner', eligible, existing, rows, derive=False)
    assert not held and copies['other'] == {} and set(copies['copy'] or {}) == {'live'}
    groups = outline.stretches([good], T0 + timedelta(hours=2))
    selected = outline.selected_groups(groups, rows, copies, existing)
    assert [line['text'] for group in selected for line in group['lines']] == [LIVE_LINE, outside]


@pytest.mark.parametrize(
    'error', [Aborted('abort'), ServiceUnavailable('down'), RetryError('retry', TimeoutError()), TimeoutError()]
)
def test_transaction_errors_reach_retry_wrapper(error):
    client = Mock()
    coll = client.collection.return_value.document.return_value.collection.return_value
    coll.where.return_value.select.return_value.limit.return_value.stream.side_effect = error
    row = copy((0, 5, LIVE_LINE))
    assert intervals.can_retry(intervals.evidence('owner', [row], client=client))
    row['_v3_evidence'] = {'bounded': False, 'near': {}, 'windows': [(T0, T0 + timedelta(minutes=1))]}
    with pytest.raises(type(error)):
        intervals.check_builder_evidence('owner', {'copy': row}, client, Mock())


def test_incomplete_transaction_recheck_is_a_race(monkeypatch):
    monkeypatch.setattr(intervals, 'evidence', Mock(return_value=None))
    with pytest.raises(Conflict, match='^source_changed$'):
        intervals.check_builder_evidence('owner', {'copy': {'_v3_evidence': {'near': {}}}}, Mock(), Mock())


@pytest.mark.parametrize('age', [timedelta(minutes=1), intervals.DEFER_AT_MOST])
def test_unknown_claim_membership_preserves_claimed_lines(monkeypatch, age):
    claim = {'start': T0, 'end': T0 + timedelta(seconds=5), 'conversation_id': 'card'}
    row = copy(
        (0, 5, LIVE_LINE),
        (10, 15, LIVE_LINE),
        claims=[claim],
        v3_pending=True,
        v3_pending_since=datetime.now(timezone.utc) - age,
    )
    sources = intervals.Sources(Mock(), None)
    cut = dict(claim, end=T0 + timedelta(seconds=15), conversation_id='old')
    sources['live'] = live((0, 5, LIVE_LINE), (10, 15, LIVE_LINE), deleted_spans=[cut])
    sources.records['old'] = {'erases_voice_samples': True}
    monkeypatch.setattr(intervals, 'evidence', Mock(return_value=sources))
    _, held = intervals.builder_evidence(
        'owner', [row], {'card': {}}, {'copy': row}, derive=False, hydrate_claims=Mock(side_effect=TimeoutError)
    )
    if age < intervals.DEFER_AT_MOST:
        assert held == {'copy'} and len(row['transcript_segments']) == 2
    else:
        assert not held and [s['start'] for s in row['transcript_segments']] == [0]


@pytest.mark.parametrize('failure', ['unreadable', 'missing', 'pages'])
def test_partial_probe_keeps_verified_cut_and_commits(monkeypatch, failure):
    from tests.unit.test_recording_intervals_unknown import AT, Client, Doc, PERSON, PROOF, card, record

    row: dict = dict(card(), v3_pending=True, v3_pending_since=AT)
    extra = Doc('extra', record())
    if failure == 'pages':
        far = AT - timedelta(days=3)
        probe = [Doc(str(i), dict(started_at=far, deleted_spans=[dict(start=far, end=far)])) for i in range(65)]
        window = [Doc(str(i), dict(started_at=AT)) for i in range(8 * 129 - 1)]
        client = Client(probe, [*window, PROOF], marker=PERSON)
    else:
        client = Client([extra, PROOF], marker=PERSON, changed=('extra',) if failure == 'missing' else ())
    stream = client.stream
    monkeypatch.setattr(client, 'stream', lambda transaction=None, **kw: stream(**kw))
    monkeypatch.setattr(intervals, 'get_firestore_client', lambda: client)
    rows = {row['id']: row}
    copies, held = intervals.builder_evidence('owner', [row], {}, rows, derive=False)
    local = copies[row['id']]
    assert local and getattr(local, 'incomplete') and intervals.can_retry(local) == (failure == 'missing')
    assert not held and not row['transcript_segments']
    intervals.check_builder_evidence('owner', rows, client, Mock())


def pending_copy(age=timedelta(minutes=1), **fields):
    since = datetime.now(timezone.utc) - age
    return copy((0, 5, LIVE_LINE), v3_pending=True, v3_pending_since=since, **fields)


OWN_CUT = {'start': T0 + timedelta(minutes=5), 'end': T0 + timedelta(minutes=6), 'conversation_id': 'own'}


@pytest.mark.parametrize('failure', ['sources', 'marker', 'none'])
@pytest.mark.parametrize('age', [timedelta(minutes=1), intervals.DEFER_AT_MOST])
@pytest.mark.parametrize(
    'fields,derive',
    [
        ({'deleted_spans': [OWN_CUT]}, False),
        ({'send_blocked_spans': [OWN_CUT]}, False),
        ({'claims': [{'conversation_id': 'card'}]}, False),
        ({}, True),
    ],
)
def test_input_outside_the_early_selection_waits_for_evidence(monkeypatch, failure, age, fields, derive):
    row = pending_copy(age, **deepcopy(fields))
    healthy = dict(live((0, 5, 'The garden is blooming this spring.')), id='healthy')
    sources = intervals.Sources(Mock(), None)
    sources['live'] = live((0, 5, LIVE_LINE), deleted_spans=[{'start': T0, 'end': T0, 'conversation_id': 'old'}])
    sources.records['old'] = None if failure == 'marker' else {'erases_voice_samples': True}
    monkeypatch.setattr(intervals, 'evidence', lambda *a, **kw: None if failure == 'sources' else sources)
    rows, eligible, original = {'copy': row, 'healthy': healthy}, [row, healthy], deepcopy(row)
    existing = {'card': {'id': 'card', 'v3_recording_ids': ['copy']}}
    _, held = intervals.builder_evidence('owner', eligible, existing, rows, derive=derive)
    waits = failure != 'none' and age < intervals.DEFER_AT_MOST
    assert held == ({'copy'} if waits else set())
    assert [r['id'] for r in eligible] == (['healthy'] if waits else ['copy', 'healthy'])
    assert (set(rows), set(existing)) == (({'healthy'}, set()) if waits else ({'copy', 'healthy'}, {'card'}))
    # Only the retry decision is made here: the outline still selects these lines itself.
    assert row == original and not sources.incomplete


@pytest.mark.asyncio
async def test_derive_never_plans_without_a_held_recording(monkeypatch):
    row, healthy = pending_copy(), dict(live((0, 5, LIVE_LINE)), id='healthy')
    monkeypatch.setattr(intervals, 'evidence', lambda *a, **kw: None)
    enqueue = Mock()
    monkeypatch.setattr(service, 'enqueue', enqueue)
    args = 'owner', [row, healthy], {}, {'copy': row, 'healthy': healthy}, UnlockedPage()
    with pytest.raises(Conflict, match='^interval_evidence_unavailable$'):
        await service._builder_evidence(*args, True, False, None)
    enqueue.assert_not_called()


@pytest.mark.parametrize(
    'change,raced',
    [
        ('phrase', False),
        ('cut_end', True),
        ('cut_start', True),
        ('cut_owner', True),
        ('cut_kind', True),
        ('second_cut', True),
        ('no_cut', True),
        ('line_text', True),
        ('line_moves_in', True),
        ('line_removed', True),
        ('started_at', True),
    ],
)
def test_commit_check_follows_the_cut_and_not_the_end_of_speech(monkeypatch, change, raced):
    """Every change that can alter the selection is a race. A new phrase after the cut is not."""
    from tests.unit.test_recording_intervals_unknown import AT, Client, Doc, PERSON, card, line, record

    after = dict(line('socket:0'), id='after', start=20.0, end=25.0, text='Later words outside of the range')
    neighbor = Doc('live', record(recording=True, transcript_segments=[line('socket:0'), after]))
    client = Client([neighbor], marker=PERSON)
    stream = client.stream
    monkeypatch.setattr(client, 'stream', lambda transaction=None, **kw: stream(**kw))
    monkeypatch.setattr(intervals, 'get_firestore_client', lambda: client)
    row: dict = dict(card(), v3_pending=True, v3_pending_since=datetime.now(timezone.utc))
    rows = {row['id']: row}
    _, held = intervals.builder_evidence('owner', [row], {}, rows, derive=False)
    assert not held and not row['transcript_segments']
    intervals.check_builder_evidence('owner', rows, client, Mock())

    [cut], lines = neighbor.row['deleted_spans'], neighbor.row['transcript_segments']
    second = timedelta(seconds=1)
    neighbor.row.update(
        {
            'phrase': {
                'transcript_segments': [*lines, dict(after, id='new', start=30.0, end=35.0)],
                'finished_at': AT + timedelta(seconds=35),
            },
            'cut_end': {'deleted_spans': [dict(cut, end=cut['end'] + second)]},
            'cut_start': {'deleted_spans': [dict(cut, start=cut['start'] + second)]},
            'cut_owner': {'deleted_spans': [dict(cut, conversation_id='another')]},
            'cut_kind': {'deleted_spans': [], 'send_blocked_spans': [cut]},
            'second_cut': {'deleted_spans': [cut, dict(cut, conversation_id='another')]},
            'no_cut': {'deleted_spans': []},
            'line_text': {'transcript_segments': [dict(lines[0], text='Other words'), after]},
            'line_moves_in': {'transcript_segments': [lines[0], dict(after, start=1.0, end=2.0)]},
            'line_removed': {'transcript_segments': [after]},
            'started_at': {'started_at': AT - second},
        }[change]
    )
    if raced:
        with pytest.raises(Conflict, match='^source_changed$'):
            intervals.check_builder_evidence('owner', rows, client, Mock())
    else:
        intervals.check_builder_evidence('owner', rows, client, Mock())
