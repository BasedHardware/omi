"""Synthetic recorded-clock contracts; no model calls or customer fixtures."""

from copy import deepcopy
import base64
from datetime import datetime, timedelta, timezone
import json
import random
import uuid
import zlib

import pytest

from utils.conversations import home_step
from utils.conversations.v3 import silent_finish
from utils.conversations.v3 import outline, planner
from utils.conversations.v3.live import FINISH_RECORDING_FIELD, FINISH_STAMP_FIELD, FINISH_WINDOW_FIELD

NOW = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)


def recording(cid='r', at=NOW, segments=None, **extra):
    return {
        'id': cid,
        'started_at': at,
        'source': 'omi',
        'recording': True,
        'transcript_segments': segments or [{'text': 'hello world', 'start': 0, 'end': 10, 'is_user': True}],
        **extra,
    }


def native_ready_fields(end):
    intent = {'finished_at': end, 'revision': 1, 'job_id': 'job'}
    return {
        'finished_at': end,
        'status': 'completed',
        'record_lane_owner': 'batch_live_v1',
        'record_audio_closed': True,
        'record_upload_revision': 7,
        'record_sealed_at': end.timestamp(),
        'finalization_job_id': 'job',
        'finalization_revision': 1,
        'private_cloud_sync_enabled': True,
        'data_protection_level': 'standard',
        'v3_native_manual_stop': intent,
        'v3_manual_end': True,
        'v3_native_manual_ready_revision': 7,
        'v3_native_manual_ready_proof': {'seal': end.timestamp(), 'intent': intent},
    }


def entry(first=1, **extra):
    return {
        'first_line': first,
        'title': 'A stable subject',
        'line': 'You made a plan.',
        'kind': 'conversation',
        'emoji': '🛠',
        'people': [],
        'sections': [],
        **extra,
    }


def test_five_minute_silence_boundary():
    row = recording(segments=[{'text': 'a', 'start': 0, 'end': 10}, {'text': 'b', 'start': 310, 'end': 320}])
    assert len(outline.stretches([row], NOW + timedelta(hours=1))) == 2
    row['transcript_segments'][1]['start'] = 309.999
    assert len(outline.stretches([row], NOW + timedelta(hours=1))) == 1


@pytest.mark.parametrize('gap', [0, 1])
def test_native_manual_cut_keeps_final_tail_and_separates_next_recording(gap):
    end = NOW + timedelta(seconds=30)
    previous = recording(
        'previous',
        segments=[
            {'text': 'opening thought', 'start': 0, 'end': 10},
            {'text': 'final decision', 'start': 21, 'end': 30},
        ],
        finished_at=end,
        v3_native_manual_stop={'finished_at': end, 'revision': 1, 'job_id': 'job'},
    )
    successor = recording('next', at=end + timedelta(seconds=gap))
    assert len(outline.stretches([previous, successor], end + timedelta(seconds=15))) == 1
    previous.update(native_ready_fields(end))
    old, new = outline.stretches([previous, successor], end + timedelta(seconds=15))
    assert old['manual_end'] and old['finished']
    assert [line['text'] for line in old['lines']] == ['opening thought', 'final decision']
    assert not new['manual_end'] and not new['finished']
    assert {line['conversation_id'] for line in new['lines']} == {'next'}


def test_ambiguous_native_overlap_keeps_existing_natural_policy():
    end = NOW + timedelta(seconds=10)
    previous = recording('previous', **native_ready_fields(end))
    overlapping = recording(
        'overlapping', at=NOW + timedelta(seconds=8), segments=[{'text': 'other source', 'start': 0, 'end': 10}]
    )
    (group,) = outline.stretches([previous, overlapping], end + timedelta(seconds=15))
    assert not group['manual_end'] and not group['finished']
    (group,) = outline.stretches([previous, overlapping], end + timedelta(minutes=6))
    assert not group['manual_end'] and group['finished']


@pytest.mark.parametrize(
    'change',
    [
        {'record_upload_revision': 8},
        {'record_sealed_at': NOW.timestamp() + 20},
        {'record_audio_closed': False},
        {'record_upload_sessions': {'producer': True}},
        {'record_audio_partial': {'generation': 1}},
        {'v3_native_manual_ready_proof': None},
        {'finalization_revision': 2},
    ],
)
def test_stale_native_readiness_does_not_fall_back_to_legacy_manual_end(change):
    end = NOW + timedelta(seconds=10)
    source = recording('native', **{**native_ready_fields(end), **change})
    (group,) = outline.stretches([source], end + timedelta(seconds=20))
    assert not group['finished'] and not group['manual_end']
    (group,) = outline.stretches([source], end + timedelta(minutes=6))
    assert group['finished'] and not group['manual_end']


def test_three_hour_window_cap_is_deterministic_on_the_recorded_clock():
    def turns(start, stop):
        return [{'text': str(t), 'start': t, 'end': t + 10} for t in range(start, stop, 60)]

    rows = [
        recording('a', segments=turns(0, 5400)),
        recording('b', NOW + timedelta(seconds=5400), segments=turns(0, 5520)),
    ]
    now = NOW + timedelta(hours=3, minutes=2)
    cap = timedelta(hours=3)
    groups = outline.stretches(rows, now, max_window=cap)
    assert groups == outline.stretches(rows[::-1], now, max_window=cap)
    earlier, later = groups
    assert earlier['finished'] and earlier['outline_ready']
    assert earlier['window_cap_end'] and not earlier['manual_end']
    assert len(earlier['lines']) == 180
    assert later['after_window_cap'] and not later['finished']
    assert later['lines'][0]['start'] == NOW + cap

    (uncapped,) = outline.stretches(rows, now, max_window=timedelta(0))
    assert uncapped['key'] == earlier['key']
    assert uncapped['lines'] == earlier['lines'] + later['lines']
    assert not uncapped['finished']


@pytest.mark.parametrize('cohesion', [False, True])
def test_resume_does_not_rejoin_the_window_cap(cohesion):
    # After the existing two-hour card split, the tail and successor fit together
    # within two hours. Without the cap guard, resumes_previous can join them.
    row = recording(segments=[{'text': str(t), 'start': t, 'end': t + 10} for t in range(0, 10920, 60)])
    groups = outline.stretches([row], NOW + timedelta(hours=3, minutes=2), max_window=timedelta(hours=3))
    windows = planner.windows(
        groups, [[entry()], [entry(resumes_previous=True)]], cohesion=cohesion, silence_gap=timedelta(minutes=15)
    )
    assert [w['lines'][0]['start'] for w in windows] == [NOW, NOW + timedelta(hours=2), NOW + timedelta(hours=3)]
    assert [w['finished'] for w in windows] == [True, True, False]


def test_recorded_clock_and_near_duplicate():
    a = recording('a', segments=[{'text': 'We should meet at the office tomorrow morning.', 'start': 1, 'end': 11}])
    b = recording('b', segments=[{'text': 'we should meet at the office tomorrow morning', 'start': 2, 'end': 12}])
    groups = outline.stretches([a, b], NOW + timedelta(hours=1))
    assert len(groups[0]['lines']) == 1
    assert groups[0]['lines'][0]['start'] == NOW + timedelta(seconds=1)


def test_repeated_speech_in_one_recording_is_kept():
    said = 'Can you hear me now over there?'
    a = recording('a', segments=[{'text': said, 'start': t, 'end': t + 2} for t in (0, 5, 10)])
    groups = outline.stretches([a], NOW + timedelta(hours=1))
    assert [line['start'] for line in groups[0]['lines']] == [NOW + timedelta(seconds=t) for t in (0, 5, 10)]


def test_duplicate_capture_needs_overlapping_time():
    said = 'Can you hear me now over there?'
    a = recording('a', segments=[{'text': said, 'start': 0, 'end': 2}])
    overlapping = recording('b', segments=[{'text': said, 'start': 1, 'end': 3}])
    later = recording('c', segments=[{'text': said, 'start': 10, 'end': 12}])
    groups = outline.stretches([a, overlapping, later], NOW + timedelta(hours=1))
    assert [line['start'] for line in groups[0]['lines']] == [NOW, NOW + timedelta(seconds=10)]


@pytest.mark.parametrize(('offset', 'count'), [(20, 2), (20.000001, 3)])
def test_duplicate_window_includes_exact_boundary_with_unsorted_segments(offset, count):
    first = recording(
        'a',
        segments=[
            {'text': 'later', 'start': 90, 'end': 91},
            {'text': 'same words', 'start': 0, 'end': 40},
        ],
    )
    second = recording('b', segments=[{'text': 'same words', 'start': offset, 'end': offset + 1}])
    groups = outline.stretches([first, second], NOW + timedelta(hours=1))
    assert sum(len(group['lines']) for group in groups) == count


def test_finished_fingerprint_invalidated_by_late_speech():
    row = recording()
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    cached = [{**group, 'finished': True}]
    row['transcript_segments'].append({'text': 'new speech', 'start': 12, 'end': 20})
    assert outline.wanted(outline.stretches([row], NOW + timedelta(hours=1)), cached)


def test_deleted_spans_are_never_rederived():
    row = recording(deleted_spans=[{'start': NOW, 'end': NOW + timedelta(seconds=11)}])
    assert outline.stretches([row], NOW + timedelta(hours=1)) == []


def test_outline_contract_and_title_cap():
    group = outline.stretches([recording()], NOW + timedelta(hours=1))[0]
    parsed = outline.parse(
        json.dumps({'conversations': [entry(title='one two three four five six seven eight')]}), group
    )
    assert parsed[0]['title'] == 'one two three four five six seven'
    assert parsed[0]['first_line'] == 1
    with pytest.raises(ValueError):
        outline.parse(json.dumps({'conversations': [entry(first=True)]}), group)


def test_two_hour_cap_cuts_after_two_hours_whatever_the_outline_sections():
    # Live speech and outline revisions must not move a cut that locks the prefix (#25829 review).
    row = recording(segments=[{'text': str(i), 'start': i * 60, 'end': i * 60 + 10} for i in range(180)])
    groups = outline.stretches([row], NOW + timedelta(hours=4))
    windows = planner.windows(groups, [[entry(sections=[{'first_line': 91, 'title': 'Next subject'}])]])
    assert len(windows) == 2
    assert windows[1]['lines'][0]['start'] == NOW + timedelta(minutes=120)
    assert all(max(line['end'] for line in w['lines']) - w['lines'][0]['start'] <= timedelta(hours=2) for w in windows)


def _locked(segments, minutes):
    return {
        'id': 'locked',
        'status': 'completed',
        'started_at': NOW,
        'finished_at': NOW + timedelta(minutes=minutes, seconds=10),
        'transcript_segments': segments,
    }


@pytest.mark.parametrize('cohesion', [False, True])
def test_a_locked_row_that_holds_none_of_the_stretch_never_cuts_it(cohesion):
    # A separate locked card ending in a pause 20 minutes into an over-cap stretch owns none of its
    # speech, so the cap ignores it and cuts at two hours (#25829 review).
    row = recording(segments=[{'text': str(i), 'start': i * 60, 'end': i * 60 + 10} for i in range(180)])
    groups = outline.stretches([row], NOW + timedelta(hours=4))
    unrelated = _locked([{'id': 'elsewhere', 'text': 'other', 'start': 0, 'end': 5}], 20)
    ownership = planner.Ownership({'locked': unrelated}, {'r': {'claims': []}})
    windows = planner.windows(groups, [[entry()]], cohesion=cohesion, ownership=ownership)
    assert [w['lines'][0]['start'] for w in windows] == [NOW, NOW + timedelta(minutes=120)]


@pytest.mark.parametrize('cohesion', [False, True])
def test_a_locked_row_holding_the_stretch_start_keeps_its_cut(cohesion):
    segments = [{'text': str(i), 'start': i * 60, 'end': i * 60 + 10} for i in range(180)]
    groups = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=4))
    prefix = _locked(deepcopy(segments[:21]), 20)
    ownership = planner.Ownership({'locked': prefix}, {'r': {'claims': []}})
    windows = planner.windows(groups, [[entry()]], cohesion=cohesion, ownership=ownership)
    # Its cut stays; the cap then counts from it (159 minutes remain, cut again at 141).
    assert [w['lines'][0]['start'] for w in windows] == [NOW, NOW + timedelta(minutes=21), NOW + timedelta(minutes=141)]
    assert windows[0]['finished']


def test_an_exact_hold_on_a_later_locked_row_beats_an_earlier_row_claim():
    # Two locked rows: the earlier one's window and audio claim cover the turn, the later one published
    # it exactly. Exact holds decide first, for the cap and the projection alike (#25829 review).
    segments = [{'id': 'x', 'text': 'held turn', 'start': 300, 'end': 330}]
    groups = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=4))
    (line,) = groups[0]['lines']
    wide = {**_locked([], 10), 'id': 'wide', 'v3_recording_ids': ['r']}
    exact = {
        'id': 'exact',
        'status': 'completed',
        'v3_recording_ids': ['r'],
        'started_at': NOW + timedelta(seconds=300),
        'finished_at': NOW + timedelta(seconds=330),
        'transcript_segments': [{'id': 'x', 'text': 'held turn', 'start': 0.0, 'end': 30.0}],
    }
    existing = {'wide': wide, 'exact': exact}
    recordings = {'r': {'claims': [{'conversation_id': 'wide', 'start': NOW, 'end': NOW + timedelta(minutes=10)}]}}
    assert planner.Ownership(existing, recordings).owner_of(line)['id'] == 'exact'
    kept = planner.preserve_finished_windows(planner.windows(groups, [[entry()]]), existing, recordings)
    assert [w.get('existing_id') for w in kept] == ['exact']
    # The exact match needs the line's own recording.
    other = {**exact, 'v3_recording_ids': ['elsewhere']}
    assert planner.Ownership({'wide': wide, 'exact': other}, recordings).owner_of(line)['id'] == 'wide'


def test_a_source_qualified_exact_hold_beats_an_earlier_legacy_one():
    # A locked legacy row (no v3_recording_ids) and an open v3 row both publish the turn exactly; the
    # row that names the line's recording owns it, even though locked rows are scanned first.
    segments = [{'id': 'x', 'text': 'held turn', 'start': 300, 'end': 330}]
    groups = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=4))
    (line,) = groups[0]['lines']
    held = [{'id': 'x', 'text': 'held turn', 'start': 0.0, 'end': 30.0}]
    span = {'started_at': NOW + timedelta(seconds=300), 'finished_at': NOW + timedelta(seconds=330)}
    legacy = {'id': 'legacy', 'status': 'completed', 'transcript_segments': held, **span}
    live = {'id': 'live', 'status': 'in_progress', 'v3_recording_ids': ['r'], 'transcript_segments': held, **span}
    assert planner.Ownership({'legacy': legacy, 'live': live}, {'r': {'claims': []}}).owner_of(line)['id'] == 'live'
    # With no source-qualified holder, the legacy exact hold still wins over containment.
    assert planner.Ownership({'legacy': legacy}, {'r': {'claims': []}}).owner_of(line)['id'] == 'legacy'


def _claimed_by(cid, minutes):
    return {'r': {'claims': [{'conversation_id': cid, 'start': NOW, 'end': NOW + timedelta(minutes=minutes)}]}}


def test_a_deleted_open_row_never_owns_a_line():
    # A deleted open card is left to the time-matched tombstone path, as before: it never takes a line
    # from the locked row whose claim covers it, even when it lists the exact segment.
    segments = [{'id': 'x', 'text': 'held turn', 'start': 300, 'end': 330}]
    groups = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=4))
    (line,) = groups[0]['lines']
    locked = {**_locked([], 10), 'v3_recording_ids': ['r']}
    gone = {
        'id': 'gone',
        'status': 'in_progress',
        'deleted': True,
        'v3_recording_ids': ['r'],
        'started_at': NOW + timedelta(seconds=300),
        'finished_at': NOW + timedelta(seconds=330),
        'transcript_segments': [{'id': 'x', 'text': 'held turn', 'start': 0.0, 'end': 30.0}],
    }
    ownership = planner.Ownership({'locked': locked, 'gone': gone}, _claimed_by('locked', 10))
    assert ownership.owner_of(line)['id'] == 'locked'


def test_an_exact_hold_needs_the_same_timing():
    # A row holding the same segment id at another time does not hold this line; the claim decides.
    segments = [{'id': 'x', 'text': 'retimed turn', 'start': 400, 'end': 430}]
    groups = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=4))
    (line,) = groups[0]['lines']
    stale = {
        'id': 'stale',
        'status': 'in_progress',
        'v3_recording_ids': ['r'],
        'started_at': NOW + timedelta(seconds=300),
        'finished_at': NOW + timedelta(seconds=500),
        'transcript_segments': [{'id': 'x', 'text': 'retimed turn', 'start': 0.0, 'end': 30.0}],
    }
    locked = {**_locked([], 10), 'v3_recording_ids': ['r']}
    ownership = planner.Ownership({'locked': locked, 'stale': stale}, _claimed_by('locked', 10))
    assert ownership.owner_of(line)['id'] == 'locked'


@pytest.mark.parametrize('cohesion', [False, True])
def test_a_tombstone_never_pins_a_cap_cut(cohesion):
    # A deleted locked card holding the first twenty minutes keeps its speech isolated in routing,
    # but the cap does not reuse its cut: the stretch is cut at two hours as if it were not there.
    segments = [{'text': str(i), 'start': i * 60, 'end': i * 60 + 10} for i in range(180)]
    groups = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=4))
    tomb = {**_locked(deepcopy(segments[:21]), 20), 'deleted': True}
    ownership = planner.Ownership({'locked': tomb}, {'r': {'claims': []}})
    assert ownership.owner_of(groups[0]['lines'][0])['id'] == 'locked'  # routing still sees it
    windows = planner.windows(groups, [[entry()]], cohesion=cohesion, ownership=ownership)
    assert [w['lines'][0]['start'] for w in windows] == [NOW, NOW + timedelta(minutes=120)]


@pytest.mark.parametrize('gap', [5, 15.056, 20])
def test_model_resume_cannot_cross_recorded_silence(gap):
    a = recording('a')
    b = recording('b', NOW + timedelta(seconds=10, minutes=gap))
    groups = outline.stretches([a, b], NOW + timedelta(hours=4))
    assert len(groups) == 2
    assert len(planner.windows(groups, [[entry()], [entry(resumes_previous=True)]])) == 2


def test_model_resume_can_undo_a_topic_split_inside_continuous_speech():
    row = recording(segments=[{'text': 'one', 'start': 0, 'end': 10}, {'text': 'two', 'start': 309, 'end': 320}])
    groups = outline.stretches([row], NOW + timedelta(hours=4))
    windows = planner.windows(groups, [[entry(), entry(2, resumes_previous=True)]])
    assert len(windows) == 1
    assert len(windows[0]['lines']) == 2


def test_model_resume_keeps_overlapping_speech_in_one_window():
    row = recording(
        segments=[
            {'text': 'long opening turn', 'start': 0, 'end': 30},
            {'text': 'overlapping short turn', 'start': 10, 'end': 15},
            {'text': 'continuing overlapping turn', 'start': 20, 'end': 40},
        ]
    )
    groups = outline.stretches([row], NOW + timedelta(hours=1))
    assert len(groups) == 1
    windows = planner.windows(groups, [[entry(), entry(3, resumes_previous=True)]])
    assert len(windows) == 1
    assert [(line['segment']['start'], line['segment']['end']) for line in windows[0]['lines']] == [
        (0, 30),
        (10, 15),
        (20, 40),
    ]


@pytest.mark.parametrize('resume', [False, True])
def test_overlapping_turns_cannot_hide_a_window_end_beyond_the_cap(resume):
    segments = [{'text': f'turn {i}', 'start': i * 60, 'end': i * 60 + 55} for i in range(120)]
    segments.extend(
        {'text': f'overlapping turn {i}', 'start': start, 'end': end}
        for i, (start, end) in enumerate([(7188, 7198), (7190, 7195), (7192, 7204), (7193, 7199)])
    )
    row = recording(segments=segments)
    groups = outline.stretches([row], NOW + timedelta(hours=4))
    entries = [entry(), entry(123, resumes_previous=True)] if resume else [entry()]
    windows = planner.windows(groups, [entries])
    built = [planner.build('synthetic', window, {'r': row}) for window in windows]
    assert len(built) == 2
    assert all(window['finished_at'] - window['started_at'] <= timedelta(hours=2) for window in built)
    assert sum(len(window['transcript_segments']) for window in built) == len(segments)


@pytest.mark.parametrize('order', ['in_order', 'reversed', 'reconnect_first'])
def test_two_hour_exchange_stays_one_window_across_reconnects_and_arrival_order(order):
    # Same recorded shape as the incident: an unrelated family chat, a 15m pause,
    # then many short socket captures during an uninterrupted exchange. Text is synthetic.
    family = recording(
        'family', NOW - timedelta(minutes=45, seconds=3.345), segments=[{'text': 'family', 'start': 0, 'end': 1800}]
    )
    chunks = [
        recording(
            f'reconnect-{i}',
            NOW + timedelta(seconds=i * 60),
            segments=[{'id': f'line-{i}', 'text': f'fundraising turn {i}', 'start': 0, 'end': 60 if i == 119 else 55}],
        )
        for i in range(120)
    ]
    arrivals = [family, *chunks]
    if order == 'reversed':
        arrivals.reverse()
    elif order == 'reconnect_first':
        arrivals = [*chunks[::2], family, *chunks[1::2]]
    groups = outline.stretches(arrivals, NOW + timedelta(hours=3))
    windows = planner.windows(groups, [[entry()], [entry(resumes_previous=True)]])
    assert len(windows) == 2
    assert {line['conversation_id'] for line in windows[0]['lines']} == {'family'}
    built = planner.build('synthetic', windows[1], {r['id']: r for r in arrivals})
    assert built['finished_at'] - built['started_at'] == timedelta(hours=2)
    assert len(built['transcript_segments']) == 120
    assert len(built['v3_recording_ids']) == 120
    assert all(s['text'].startswith('fundraising') for s in built['transcript_segments'])


def test_explicit_end_finishes_at_once_without_shortening_automatic_boundary():
    end = NOW + timedelta(seconds=10)
    automatic = recording(finished_at=end)
    assert not outline.stretches([automatic], end + timedelta(seconds=30))[0]['finished']
    manual = dict(automatic, v3_manual_end=True)
    assert outline.stretches([manual], end)[0]['finished']


def test_new_people_prevent_resume():
    groups = outline.stretches([recording('a'), recording('b', NOW + timedelta(minutes=10))], NOW + timedelta(hours=4))
    assert len(planner.windows(groups, [[entry(people=['A'])], [entry(people=['B'], resumes_previous=True)]])) == 2


def test_split_retains_live_id_and_locked_title():
    row = recording(segments=[{'text': 'one', 'start': 0, 'end': 10}, {'text': 'two', 'start': 20, 'end': 30}])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    windows = planner.windows([group], [[entry(), entry(2, kind='voice_work')]])
    prior = {
        'id': 'live-id',
        'status': 'in_progress',
        'title_locked': True,
        'structured': {'title': 'Original title', 'emoji': '🌳'},
    }
    built = planner.build('synthetic', windows[0], {'r': row}, prior)
    assert built['id'] == 'live-id'
    assert built['structured']['title'] == 'Original title'
    assert [s['text'] for s in built['transcript_segments']] == ['one']
    assert planner.build('synthetic', windows[1], {'r': row})['id'] != 'live-id'


@pytest.mark.parametrize(
    'old,new,age,rewrites,expected',
    [
        (2000, 99, 1, 0, False),
        (2000, 100, 1, 0, True),
        (500, 49, 1, 0, False),
        (500, 50, 1, 0, True),
        (2000, 100, 24, 0, True),
        (2000, 100, 24.001, 0, False),
        (2000, 100, 1, 1, False),
        (500, 0, 1, 0, False),
    ],
)
def test_late_audio_threshold_edges(old, new, age, rewrites, expected):
    assert (
        planner.late_rewrite(
            previous_words=old, new_words=new, ended_at=NOW, now=NOW + timedelta(hours=age), rewrites=rewrites
        )
        is expected
    )


def test_manual_end_prevents_a_short_gap_resume():
    a = recording('a', finished_at=NOW + timedelta(seconds=10), v3_manual_end=True)
    b = recording('b', NOW + timedelta(seconds=30))
    groups = outline.stretches([a, b], NOW + timedelta(seconds=40))
    assert len(groups) == 2
    windows = planner.windows(groups, [[entry()], [entry(resumes_previous=True)]])
    assert len(windows) == 2
    assert windows[0]['finished'] is True
    assert windows[1]['finished'] is False


def test_rebuild_preserves_discard_lock_and_user_title():
    row = recording()
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    window = planner.windows([group], [[entry()]])[0]
    prior = {
        'id': 'c',
        'status': 'in_progress',
        'discarded': True,
        'is_locked': True,
        'title_locked': True,
        'user_title': 'My edit',
        'structured': {'title': 'Kept title', 'emoji': '🌳'},
    }
    result = planner.build('u', window, {'r': row}, prior)
    assert result['discarded'] and result['is_locked'] and result['title_locked']
    assert result['user_title'] == 'My edit' and result['structured']['title'] == 'Kept title'
    # A paid-plan unlock already applied to the conversation must also survive.
    prior['is_locked'] = False
    row['is_locked'] = True
    assert planner.build('u', window, {'r': row}, prior)['is_locked'] is False


def test_manual_end_after_last_speech_closes_preceding_stretch():
    row = recording(finished_at=NOW + timedelta(seconds=25), v3_manual_end=True)
    group = outline.stretches([row], NOW + timedelta(seconds=30))[0]
    assert group['finished'] and group['manual_end']


def test_outline_fallback_is_valid_and_deterministic():
    group = outline.stretches([recording()], NOW + timedelta(hours=1))[0]
    entries = outline.fallback(group)
    assert entries == outline.fallback(group)
    assert outline.parse(json.dumps({'conversations': entries}), group)


@pytest.mark.parametrize(
    'text,words',
    [
        ('hello世界', 3),
        ('会議の時間です。', 7),
        ('今天开会。', 4),
        ('カタカナとｶﾅ', 7),
        ('한국어', 3),
        ('한국어', 3),
        ('ภาษาไทย', 7),
        ('สวัสดี', 4),
        ('ASCII\twith\nspace !', 4),
        ('Latin 世界，again', 4),
        ('', 0),
    ],
)
def test_transcript_word_floor_counts_mixed_script_without_punctuation(text, words):
    assert planner.word_count([{'text': text}]) == words


@pytest.mark.parametrize('letter', ['界', 'あ'])
@pytest.mark.parametrize('words', [149, 150])
def test_finished_script_aware_window_respects_home_word_floor(letter, words):
    row = recording(segments=[{'text': letter * words, 'start': 0, 'end': 10}])
    group = outline.stretches([row], NOW + timedelta(minutes=10))[0]
    window = planner.windows([group], [[entry()]])[0]
    assert window['finished']
    assert planner.build('u', window, {'r': row})['home_hidden'] is (words < 150)
    # Some projection callers supply no stretch count and use the copied segments.
    window.pop('_stretch_words', None)
    assert planner.build('u', window, {'r': row})['home_hidden'] is (words < 150)


@pytest.mark.parametrize('words', [5, 40])
def test_manual_end_with_any_speech_is_visible_and_sticky(words):
    row = recording(
        segments=[{'text': 'speech ' * words, 'start': 0, 'end': 10}],
        finished_at=NOW + timedelta(seconds=10),
        v3_manual_end=True,
    )
    group = outline.stretches([row], NOW + timedelta(seconds=11))[0]
    window = planner.windows([group], [[entry()]])[0]
    built = planner.build('u', window, {'r': row})
    assert built['manual_end'] is True and built['home_hidden'] is False
    built['status'] = 'completed'
    window['manual_end'] = False  # late audio no longer carries the original cut
    rebuilt = planner.build('u', window, {'r': row}, built)
    assert rebuilt['manual_end'] is True and rebuilt['home_hidden'] is False


@pytest.mark.parametrize('native', [False, True])
@pytest.mark.parametrize('recognized', [False, True])
@pytest.mark.parametrize('kind', ['conversation', 'media', 'background'])
def test_six_word_manual_end_visible(native, recognized, kind):
    end = NOW + timedelta(seconds=10)
    fields = native_ready_fields(end) if native else {'finished_at': end, 'v3_manual_end': True}
    row = recording(
        segments=[{'text': 'one two three four five six', 'start': 0, 'end': 10, 'is_user': recognized}], **fields
    )
    group = outline.stretches([row], end + timedelta(seconds=1))[0]
    window = planner.windows([group], [[entry(kind=kind)]])[0]
    built = planner.build('u', window, {'r': row})
    assert built['manual_end'] and not built['home_hidden']
    assert built['outline_kind'] == kind


@pytest.mark.parametrize(
    'setting,words,hidden', [(None, 149, True), (None, 150, False), ('0', 6, False), ('off', 6, False)]
)
def test_uncertain_background_uses_own_words(monkeypatch, setting, words, hidden):
    key = 'CONVERSATIONS_V3_UNCERTAIN_BACKGROUND_MIN_WORDS'
    monkeypatch.delenv(key, raising=False)
    if setting is not None:
        monkeypatch.setenv(key, setting)
    row = recording(segments=[{'text': 'word ' * words, 'start': 0, 'end': 10}])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    window = planner.windows([group], [[entry(kind='background')]])[0]
    window['_stretch_words'] = 300
    built = planner.build('u', window, {'r': row})
    assert built['home_hidden'] is hidden
    assert built['home_hidden_reason'] == (
        'uncertain_background_below_word_minimum' if hidden else 'wearer_recognition_uncertain'
    )


def test_only_final_fragment_of_manual_end_bypasses_classification():
    row = recording(
        segments=[
            {'text': 'broadcast', 'start': 0, 'end': 7190},
            {'text': 'another broadcast', 'start': 7200, 'end': 7210},
        ],
        finished_at=NOW + timedelta(seconds=7210),
        v3_manual_end=True,
    )
    groups = outline.stretches([row], NOW + timedelta(seconds=7211))
    windows = planner.windows(groups, [[entry(kind='media'), entry(2, kind='media')]])
    built = [planner.build('u', window, {'r': row}) for window in windows]
    assert [(r['manual_end'], r['home_hidden']) for r in built] == [(False, True), (True, False)]


@pytest.mark.parametrize('native', [False, True])
def test_validated_empty_finish_gets_one_visible_row_without_derived_work(native, monkeypatch):
    monkeypatch.setenv('HOME_STEP_PROJECTION', 'on')
    end = NOW + timedelta(seconds=10)
    fields = native_ready_fields(end) if native else dict(status='completed', finished_at=end, v3_manual_end=True)
    source = recording(**fields)
    source['transcript_segments'] = []
    inputs = {source['id']: source}
    (row,) = silent_finish.rows_for_sources('u', inputs, {}, [])
    assert row['manual_end'] and not row['home_hidden'] and row['terminal_no_derived_effects']
    assert row['transcript_segments'] == []
    assert home_step.classify(row) == home_step.READY
    assert home_step.classify({**row, 'finished_at': end - timedelta(days=2)}) == home_step.READY
    assert not silent_finish.rows_for_sources('u', inputs, {row['id']: row}, [])
    for flags in (
        {'deleted': True},
        {'discarded': True},
        {'data_protection_level': 'private'},
        {'deleted_spans': [{}]},
    ):
        assert not silent_finish.rows_for_sources('u', {source['id']: {**source, **flags}}, {}, [])


@pytest.mark.parametrize(
    'recognized,words,expected_hidden', [(False, 150, False), (True, 150, True), (False, 149, True)]
)
def test_background_visibility_requires_wearer_recognition(recognized, words, expected_hidden, monkeypatch):
    monkeypatch.delenv('CONVERSATIONS_V3_UNCERTAIN_BACKGROUND_MIN_WORDS', raising=False)
    row = recording(segments=[{'id': 's', 'text': 'speech ' * words, 'start': 0, 'end': 10, 'is_user': recognized}])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    result = planner.build('u', planner.windows([group], [[entry(kind='background')]])[0], {'r': row})
    assert result['home_hidden'] is expected_hidden
    assert result['kind'] == ('background' if recognized else 'conversation')
    assert result['home_hidden_reason'] == (
        'background_wearer_recognized'
        if recognized
        else 'wearer_recognition_uncertain' if words >= 150 else 'uncertain_background_below_word_minimum'
    )


def test_uncertain_background_manual_end_uses_intent_without_word_minimum():
    row = recording(
        segments=[{'text': 'five words about a plan', 'start': 0, 'end': 10, 'is_user': False}],
        v3_manual_end=True,
        finished_at=NOW + timedelta(seconds=10),
    )
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    result = planner.build('u', planner.windows([group], [[entry(kind='background')]])[0], {'r': row})
    assert result['manual_end'] and not result['home_hidden'] and result['kind'] == 'conversation'


@pytest.mark.parametrize(
    'kind,reason',
    [('conversation', 'below_word_minimum'), ('background', 'uncertain_background_below_word_minimum')],
)
def test_short_automatic_conversation_stays_listed_when_switched_on(monkeypatch, kind, reason):
    key = 'CONVERSATIONS_V3_HOME_LIST_SHORT'
    row = recording(segments=[{'text': 'word ' * 40, 'start': 0, 'end': 10}])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    window = planner.windows([group], [[entry(kind=kind)]])[0]
    monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv('CONVERSATIONS_V3_UNCERTAIN_BACKGROUND_MIN_WORDS', raising=False)
    hidden = planner.build('u', window, {'r': row})
    assert hidden['home_hidden'] is True and hidden['home_hidden_reason'] == reason
    monkeypatch.setenv(key, 'on')
    listed = planner.build('u', window, {'r': row})
    # Listed, and the reason still names the minimum: that is what keeps it out of created delivery.
    assert listed['home_hidden'] is False and listed['home_hidden_reason'] == reason
    assert listed['kind'] == 'conversation'


def test_media_stays_hidden_when_short_conversations_are_listed(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_HOME_LIST_SHORT', 'on')
    row = recording(segments=[{'text': 'television ' * 40, 'start': 0, 'end': 10, 'is_user': False}])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    result = planner.build('u', planner.windows([group], [[entry(kind='media')]])[0], {'r': row})
    assert result['home_hidden'] is True and result['home_hidden_reason'] == 'media'


def test_media_stays_hidden_without_recognition():
    row = recording(segments=[{'text': 'television ' * 300, 'start': 0, 'end': 10, 'is_user': False}])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    result = planner.build('u', planner.windows([group], [[entry(kind='media')]])[0], {'r': row})
    assert result['home_hidden'] and result['kind'] == 'media' and result['home_hidden_reason'] == 'media'


def test_piece_trim_uses_playback_clock_for_171_second_capture_skew():
    row = recording(
        audio_files=[
            {
                'id': 'f',
                'started_at': NOW + timedelta(seconds=171),
                'chunk_timestamps': [(NOW + timedelta(seconds=171)).timestamp()],
                'playback_start': NOW.timestamp(),
                'duration': 10,
            }
        ]
    )
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    built = planner.build('u', planner.windows([group], [[entry()]])[0], {'r': row})
    assert built['recording_pieces'] == [{'recording_id': 'r', 'audio_file_id': 'f', 'start': 0, 'end': 10}]


def test_copy_keeps_strongest_protection_and_custom_stt_provenance():
    plain = recording('a', segments=[{'text': 'first part of the talk', 'start': 0, 'end': 10}])
    guarded = recording(
        'b',
        NOW + timedelta(seconds=20),
        segments=[{'text': 'second part of the talk', 'start': 0, 'end': 10}],
        data_protection_level='enhanced',
        uses_custom_stt=True,
    )
    plain['data_protection_level'] = 'standard'
    group = outline.stretches([plain, guarded], NOW + timedelta(hours=1))[0]
    window = planner.windows([group], [[entry()]])[0]
    built = planner.build('synthetic', window, {'a': plain, 'b': guarded})
    assert built['v3_recording_ids'] == ['a', 'b']
    assert built['data_protection_level'] == 'enhanced'
    assert built['uses_custom_stt'] is True
    # A conversation that is already enhanced never drops back to standard.
    only_plain = planner.windows([outline.stretches([plain], NOW + timedelta(hours=1))[0]], [[entry()]])[0]
    rebuilt = planner.build(
        'synthetic',
        only_plain,
        {'a': plain},
        {
            'id': 'kept',
            'data_protection_level': 'enhanced',
            'started_at': NOW,
            'finished_at': NOW + timedelta(seconds=10),
        },
    )
    assert rebuilt['data_protection_level'] == 'enhanced' and rebuilt['uses_custom_stt'] is False


def test_late_merge_keeps_a_repeated_sentence_but_not_a_recaptured_one():
    said = 'Can you hear me now over there?'
    row = recording(segments=[{'text': said, 'start': 0, 'end': 2}, {'text': said, 'start': 10, 'end': 12}])
    window = planner.windows([outline.stretches([row], NOW + timedelta(hours=1))[0]], [[entry()]])[0]
    prior = {
        'id': 'c',
        'status': 'completed',
        'started_at': NOW,
        'finished_at': NOW + timedelta(seconds=12),
        # The stored copy already has the first utterance (another id, overlapping time).
        'transcript_segments': [{'id': 'stored', 'text': said, 'start': 0.5, 'end': 2.5}],
    }
    built = planner.build('u', window, {'r': row}, prior)
    assert [s['start'] for s in built['transcript_segments']] == [0.5, 10.0]


def test_copy_carries_the_recording_location_and_keeps_its_own():
    here = {'latitude': 1.5, 'longitude': 2.5, 'address': 'Synthetic street'}
    row = recording(geolocation=here)
    window = planner.windows([outline.stretches([row], NOW + timedelta(hours=1))[0]], [[entry()]])[0]
    assert planner.build('u', window, {'r': row})['geolocation'] == here
    kept = {'latitude': 9.0, 'longitude': 9.0}
    prior = {
        'id': 'c',
        'status': 'completed',
        'started_at': NOW,
        'finished_at': NOW + timedelta(seconds=10),
        'geolocation': kept,
    }
    assert planner.build('u', window, {'r': row}, prior)['geolocation'] == kept


def test_finish_sli_keeps_adjacent_cuts_on_their_own_cards():
    a = recording('a', NOW, finished_at=NOW + timedelta(seconds=15), v3_manual_end=True)
    b = recording('b', NOW + timedelta(seconds=16), finished_at=NOW + timedelta(seconds=35), v3_manual_end=True)
    c = recording('c', NOW + timedelta(seconds=36), finished_at=NOW + timedelta(seconds=45), v3_manual_end=True)
    c['transcript_segments'] = []
    groups = outline.stretches([a, b, c], NOW + timedelta(minutes=2), finish_routes=set())
    windows = planner.windows(groups, [[entry()], [entry()]])
    assert [w['_finish_sli_sources'] for w in windows] == [('a',), ('b',)]


def test_finish_sli_binds_a_native_finish_window_to_its_recording():
    # SCA-4489 x #25992: a native Finish cuts through its sealed tail, not a recording cut, and must still
    # carry its recording into the Finish→Home window binding. Unmeasured passes carry nothing.
    end = NOW + timedelta(seconds=30)
    native = recording('native', **native_ready_fields(end))
    (group,) = outline.stretches([native], end + timedelta(seconds=1), finish_routes=set())
    assert group['native_manual_end'] and group['manual_end']
    assert group['_finish_sli_sources'] == ('native',)
    (unmeasured,) = outline.stretches([dict(native)], end + timedelta(seconds=1))
    assert unmeasured['manual_end'] and '_finish_sli_sources' not in unmeasured


def test_native_tail_cannot_cut_when_earlier_overlapping_speech_continues_past_stop():
    end = NOW + timedelta(seconds=30)
    overlapping = recording('overlapping', segments=[{'text': 'continuous speech', 'start': 0, 'end': 60}])
    native = recording('native', at=NOW + timedelta(seconds=10), **native_ready_fields(end))
    successor = recording('successor', at=NOW + timedelta(seconds=70))
    (group,) = outline.stretches([overlapping, native, successor], NOW + timedelta(seconds=90))
    assert not group['manual_end'] and not group['finished']
    assert [line['conversation_id'] for line in group['lines']] == ['overlapping', 'native', 'successor']


def test_inert_native_stop_does_not_mask_legacy_manual_end():
    end = NOW + timedelta(seconds=12)
    legacy = recording('legacy', finished_at=end, v3_manual_end=True, v3_native_manual_stop={'finished_at': end})
    (group,) = outline.stretches([legacy], end + timedelta(seconds=1))
    assert group['legacy_manual_end'] and group['finished']
    assert not group['native_manual_end']


@pytest.mark.parametrize('cohesion', [False, True])
@pytest.mark.parametrize('silence_gap', [timedelta(minutes=5), timedelta(minutes=15)])
def test_outline_reuses_identical_prefix_and_numbered_lines_after_append(cohesion, silence_gap):
    row = recording(segments=[{'text': 'Hablamos de la entrega', 'start': 0, 'end': 10, 'is_user': True}])

    def render(cache_prefix):
        (group,) = outline.stretches([row], NOW + timedelta(hours=1), silence_gap=silence_gap)
        return outline.messages(
            group, timezone.utc, cohesion=cohesion, silence_gap=silence_gap, cache_prefix=cache_prefix
        )

    legacy = render(False)
    initial = render(True)
    row['transcript_segments'].append({'text': 'Mañana confirmamos', 'start': 6 * 10, 'end': 70, 'is_user': True})
    updated = render(True)
    assert initial[0] == updated[0] == ('system', outline.OUTLINE_CACHE_PREFIX)
    assert initial[2][1].split('\n\nStretch')[0] == 'Transcript:\n' + legacy[1][1].split('\n\nTranscript:\n')[1]
    assert updated[2][1].startswith(initial[2][1].split('\n\nStretch')[0] + '\n')
    assert updated[2][1].endswith('Stretch 12:00 to 12:01.')


@pytest.mark.parametrize('cohesion', [False, True])
def test_transcript_size_cap_replans_failed_projection(monkeypatch, cohesion):

    rng = random.Random(2918)
    segments = [
        {
            'text': ' '.join(base64.b64encode(rng.randbytes(21)).decode() for _ in range(500)),
            'start': i * 10,
            'end': i * 10 + 8,
            'id': str(i),
        }
        for i in range(100)
    ]
    source = recording(segments=segments)
    recordings = {'r': source}
    groups = outline.stretches([source], NOW + timedelta(hours=1))
    outlines = [[entry()]]
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'off')
    (oversized,) = planner.windows(groups, outlines, cohesion=cohesion)
    raw = planner.build('u', oversized, recordings)
    assert len(zlib.compress(json.dumps(raw['transcript_segments']).encode())) > 1048487

    monkeypatch.delenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP')

    def replan():
        planned = planner.windows(groups, outlines, cohesion=cohesion)
        return [planner.build('u', window, recordings) for window in planned]

    recovered = replan()
    assert len(recovered) > 1
    assert [row['id'] for row in recovered] == [row['id'] for row in replan()]
    assert [segment['id'] for row in recovered for segment in row['transcript_segments']] == [
        segment['id'] for segment in segments
    ]
    for row in recovered:
        compressed = zlib.compress(json.dumps(row['transcript_segments']).encode())
        assert len(base64.b64encode(bytes(28) + compressed.hex().encode())) < planner.TRANSCRIPT_BUDGET


FIELD_LIMIT = 1048487  # Firestore's per-property limit
DOCUMENT_LIMIT = 1024 * 1024


def dinner_segments(lines=702, minutes=65):
    """Normal speech with production-shaped segment metadata (provider stamps, scopes, ids, translations)."""
    rng = random.Random(4971)
    vocabulary = [
        ''.join(rng.choice('abcdefghijklmnopqrstuvwxyz') for _ in range(rng.randint(2, 9))) for _ in range(2500)
    ]
    step = minutes * 60 / lines
    job, session = f'{rng.getrandbits(128):032x}', f'{rng.getrandbits(64):016x}'
    segments = []
    for i in range(lines):
        speaker = rng.randint(0, 3)
        text = ' '.join(rng.choice(vocabulary) for _ in range(rng.randint(6, 21))).capitalize() + '.'
        segment = {
            'id': f'{rng.getrandbits(128):032x}',
            'text': text,
            'speaker': f'SPEAKER_{speaker:02d}',
            'speaker_id': speaker,
            'is_user': speaker == 0,
            'person_id': f'{rng.getrandbits(96):024x}' if speaker else None,
            'start': round(i * step, 3),
            'end': round(i * step + step * 0.9, 3),
            'stt_provider': 'soniox',
            'speaker_id_scope': f'final:batch:{job}:{i // 40:04d}:{"diarization-v2"}:{session}',
            'provider_speaker': {
                'provider': 'soniox',
                'id': speaker,
                'scope': f'final:batch:{job}:{i // 40}',
                'timing_store': 'batch',
            },
        }
        if i % 3 == 0:
            segment['translations'] = [{'lang': 'es', 'text': ' '.join(rng.choice(vocabulary) for _ in range(12))}]
        segments.append(segment)
    return segments


def main_capped(lines):
    """main's estimate cut (no ownership, main's 900 KiB budget, no evidence budget): the reference."""
    parts, offset = [], 0
    sizes = [planner._transcript_bytes(line) for line in lines]  # pyright: ignore[reportPrivateUsage]
    budget = planner.MAIN_TRANSCRIPT_BUDGET
    remaining = sum(sizes)
    while remaining > budget or max(line['end'] for line in lines[offset:]) - lines[offset]['start'] > planner.CAP:
        limit = lines[offset]['start'] + planner.CAP
        cut, latest, size = None, lines[offset]['end'], sizes[offset]
        for i in range(offset + 1, len(lines)):
            if latest > limit:
                break
            cut = i
            if size + sizes[i] > budget:
                break
            size += sizes[i]
            latest = max(latest, lines[i]['end'])
        if cut is None and len(lines) - offset == 1 and latest <= limit:
            break
        parts.append(lines[offset:cut])
        remaining -= sum(sizes[offset:cut])
        offset = cut
    parts.append(lines[offset:])
    return parts


def ids(parts):
    return [[line['segment']['id'] for line in part] for part in parts]


def row_ids(rows):
    return [[segment['id'] for segment in row['transcript_segments']] for row in rows]


def starts(parts):
    return {part[0] for part in parts[1:]}


def scaled(monkeypatch, factor=10):
    """Every size bound / ``factor`` (both estimate budgets, the commit-size limits and the speaker storage's
    capacities): the same planning and storage decisions on a ``factor``-th of the lines."""
    from utils.conversations import speaker_grouping_storage as storage
    from utils.conversations.v3 import size_check

    for module, names in (
        (planner, ('TRANSCRIPT_BUDGET', 'MAIN_TRANSCRIPT_BUDGET')),
        (size_check, ('FIELD_LIMIT', 'DOCUMENT_LIMIT', 'HARD_FIELD_LIMIT', 'HARD_DOCUMENT_LIMIT')),
        (
            storage,
            (
                'MAX_SEGMENTS',
                'MAX_BYTES',
                'MAX_ENCODED_BYTES',
                'MAX_TIMING_UNITS',
                'MAX_TIMING_TOTAL_BYTES',
                'MAX_TIMING_TOTAL_ENCODED_BYTES',
            ),
        ),
    ):
        for name in names:
            monkeypatch.setattr(module, name, getattr(module, name) // factor)
    return size_check


def as_main(monkeypatch):
    """main's planner: its 900 KiB estimate budget and no evidence budget."""
    monkeypatch.setattr(planner, 'TRANSCRIPT_BUDGET', planner.MAIN_TRANSCRIPT_BUDGET)
    monkeypatch.setattr(planner, 'EVIDENCE_SHARE', float('inf'))


async def plan_rows(monkeypatch, groups, recordings, existing=None, *, cohesion=False, outlines=None):
    """Rows of the real ``_plan_projection``, as the reconcile pass hands them to ``commit_projection``."""
    from utils.conversations.v3 import service, visibility
    from utils.conversations.v3.outline import SILENCE

    monkeypatch.setattr(visibility, 'hydrate_recognition', lambda *_args: None)
    return await service._plan_projection(  # pyright: ignore[reportPrivateUsage]
        'u',
        groups,
        outlines or [[entry()] for _ in groups],
        recordings,
        existing or {},
        {},
        derive=False,
        live=False,
        on_open=False,
        conversation_id=None,
        custom_timing=False,
        refine_locked=False,
        cohesion=cohesion,
        silence_gap=SILENCE,
        owner_cuts=None,
        now=NOW + timedelta(hours=5),
        lock_delay=timedelta(minutes=5),
        run_id=None,
        first_open_gating=False,
    )


async def main_rows(monkeypatch, *args, **kwargs):
    with monkeypatch.context() as main:
        as_main(main)
        return await plan_rows(monkeypatch, *args, **kwargs)


def committed(rows, existing):
    """(field, document) bytes of what ``commit_projection`` writes for each row (its ``prepare``)."""
    from database.conversations_v3_row_codec import CHECKED_ENCODING, encode_row
    from utils.firestore_document_size import estimate_firestore_document_bytes as size

    result = []
    for row in rows:
        document = row.get(CHECKED_ENCODING) or encode_row('u', row, existing.get(row['id']), allow_offload=False)
        result.append(
            (
                size({'transcript_segments': document['transcript_segments']}, None),
                size(document, f"users/u/conversations/{row['id']}"),
            )
        )
    return result


def placements(rows, existing=None):
    """``{(segment id, start): (provider, unit, label, timing store)}`` after the commit codec's round trip."""
    from database import conversations as stored
    from database.conversations_v3_row_codec import CHECKED_ENCODING, encode_row
    from utils.conversations.speaker_grouping_storage import reveal_segments

    result = {}
    for row in rows:
        encoded = row.get(CHECKED_ENCODING) or encode_row(
            'u', row, (existing or {}).get(row['id']), allow_offload=False
        )
        segments = deepcopy(
            stored.decode_transcript_segments_blob(
                'u', encoded['transcript_segments'], bool(encoded.get('transcript_segments_compressed'))
            )
        )
        assert reveal_segments(segments, 'u', report_rejection=False)
        origin = row['started_at'].timestamp()
        for segment in segments:
            speaker = segment.get('provider_speaker') or {}
            key = (segment['id'], round(origin + segment['start'], 3))
            assert key not in result
            result[key] = tuple(speaker.get(field) for field in ('provider', 'scope', 'id', 'timing_store'))
    return result


def test_size_and_evidence_budgets_cut_append_only(monkeypatch):
    """The default estimate budget is twice main's; ``budgets`` plans a stretch with main's; cuts are recorded."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    segments = dinner_segments(lines=140, minutes=60)
    groups = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=2))
    lines = groups[0]['lines']
    cuts = set(), set()
    doubled = planner.windows(groups, [[entry()]], cuts=cuts)
    assert len(doubled) < len(main_capped(lines)) and (cuts[0] or cuts[1])
    key = planner.stretch_key(groups[0])
    fallback = planner.windows(groups, [[entry()]], budgets={key: planner.MAIN_TRANSCRIPT_BUDGET})
    assert ids(w['lines'] for w in fallback) == ids(main_capped(lines))
    assert all(w[planner.STRETCH_FIELD] == key for w in fallback)
    previous = set()
    for count in (40, 80, 120, 140):  # cuts never move as speech is appended
        prefix = outline.stretches([recording(segments=segments[:count])], NOW + timedelta(hours=2))
        made = starts(ids(w['lines'] for w in planner.windows(prefix, [[entry()]])))
        assert previous <= made
        previous = made


@pytest.mark.asyncio
@pytest.mark.parametrize('level', ['standard', 'enhanced'])
async def test_dinner_density_stretch_is_one_row(monkeypatch, level):
    """Production shape (702 lines in 65 minutes, main 485 + 217) at a tenth: one row, inside the limits."""
    from database.conversations_v3_row_codec import CHECKED_ENCODING

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    size_check = scaled(monkeypatch)
    source = recording(segments=dinner_segments(lines=70), data_protection_level=level)
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    assert len(main_capped(groups[0]['lines'])) == 2
    (row,) = await plan_rows(monkeypatch, groups, {'r': source})
    assert len(row['transcript_segments']) == 70 and CHECKED_ENCODING in row
    ((field, document),) = committed([row], {})
    assert field <= size_check.FIELD_LIMIT and document <= size_check.DOCUMENT_LIMIT


@pytest.mark.asyncio
@pytest.mark.parametrize('units', ['per_batch_job', 'one_unit'])
async def test_three_hour_dense_stretch_keeps_every_placement_main_keeps(monkeypatch, units):
    """Three hours of dense speech: about half main's cuts, and per line the same speaker provenance after the
    commit codec round trip. One large batch unit makes the evidence budget cut before the estimate does."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    segments = dinner_segments(lines=150, minutes=180)
    if units == 'one_unit':
        for segment in segments:
            segment['provider_speaker']['scope'] = 'final:batch:one-unit'
    source = recording(segments=segments)
    groups = outline.stretches([source], NOW + timedelta(hours=5))
    rows = await plan_rows(monkeypatch, groups, {'r': source})
    main = await main_rows(monkeypatch, groups, {'r': source})
    assert row_ids(main) == ids(main_capped(groups[0]['lines']))
    assert len(rows) < len(main) if units == 'per_batch_job' else len(rows) <= len(main)
    assert all(row['finished_at'] - row['started_at'] <= planner.CAP for row in rows)
    assert placements(rows) == placements(main)
    assert sum(value[1] is not None for value in placements(rows).values()) == 150


def real_shaped_dinner(lines=702, first_unit=679, minutes=65):
    """The owner's dinner shape: two batch units (679 + 23 lines), uuid segment ids, ~75 B per unit member and
    ~227 B of compact timing record per line."""
    rng = random.Random(702)
    segments = dinner_segments(lines=lines, minutes=minutes)
    job = 'final:batch:' + ''.join(rng.choice('0123456789abcdef') for _ in range(64))
    for index, segment in enumerate(segments):
        segment['id'] = str(uuid.UUID(int=rng.getrandbits(128)))
        segment['provider_speaker'] = {
            'provider': 'soniox',
            'id': segment['speaker_id'],
            'scope': f"{job}:{0 if index < first_unit else 1:04d}",
            'timing_store': 'batch',
        }
    return segments


def test_evidence_accounting_is_exact(monkeypatch):
    """The planner's unit envelope bytes are the plaintext the storage encrypts, and its encrypted length exact."""
    from utils.conversations import speaker_grouping_storage as storage
    from utils.encryption import decrypt

    monkeypatch.setattr(storage, 'MAX_SEGMENTS', 1)  # the timing fallback
    segments = real_shaped_dinner(lines=60, first_unit=40)
    lines = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=2))[0]['lines']
    tally = planner._Evidence()  # pyright: ignore[reportPrivateUsage]
    costs = [planner._evidence_cost(line) for line in lines]  # pyright: ignore[reportPrivateUsage]
    assert tally.admits_all(costs)
    stored = deepcopy([line['segment'] for line in lines])
    storage.protect_segments(stored, 'u')
    sidecars = [s[storage.FIELD] for s in stored if storage.FIELD in s]
    assert sorted(len(decrypt(s, 'u')) for s in sidecars) == sorted(unit for _, unit in tally.units.values())
    assert sorted(map(len, sidecars)) == sorted(
        planner._encrypted(u) for _, u in tally.units.values()
    )  # pyright: ignore[reportPrivateUsage]
    compact = sum(cost[3] for cost in costs)
    assert tally.compact == compact and 215 <= compact / 60 <= 240
    assert 70 <= (tally.units[costs[0][1]][1] - costs[0][4]) / 39 <= 80  # ~75 B per member, as in production


@pytest.mark.asyncio
async def test_real_shaped_dinner_is_one_row_with_main_placements(monkeypatch):
    """Owner's 702-line dinner at a tenth (68 + 2 lines): its large unit fits 95% of the per-unit cap (70% would
    cut it near line 61, as round 7 did at 609), so it is one row with main's per-line provenance."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    source = recording(segments=real_shaped_dinner(lines=70, first_unit=68), data_protection_level='enhanced')
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    (row,) = await plan_rows(monkeypatch, groups, {'r': source})
    main = await main_rows(monkeypatch, groups, {'r': source})
    assert len(main) == 2 and len(row['transcript_segments']) == 70
    assert placements([row]) == placements(main)
    assert sum(value[1] is not None for value in placements([row]).values()) == 70
    with monkeypatch.context() as old:
        old.setattr(planner, 'EVIDENCE_SHARE', 0.7)
        assert len(planner.windows(groups, [[entry()]])) == 2  # round 7's margin split it


def test_a_130_minute_dinner_cuts_once_at_the_two_hour_cap(monkeypatch):
    """Review replays (130 minutes: main 485 + 217, this budget 648 + 54), at a tenth: one cut, by the two-hour cap,
    every part within two hours and no more parts than main."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    groups = outline.stretches([recording(segments=dinner_segments(lines=72, minutes=130))], NOW + timedelta(hours=4))
    cuts = set(), set()
    parts = planner.windows(groups, [[entry()]], cuts=cuts)
    assert len(parts) == 2 == len(main_capped(groups[0]['lines'])) and cuts == (set(), set())
    assert all(max(l['end'] for l in w['lines']) - w['lines'][0]['start'] <= planner.CAP for w in parts)


def test_two_hour_cap_still_applies(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    lines = [{'id': str(i), 'text': 'short words', 'start': 60 * i, 'end': 60 * i + 50} for i in range(180)]
    groups = outline.stretches([recording(segments=lines)], NOW + timedelta(hours=4))
    cuts = set(), set()
    parts = planner.windows(groups, [[entry()]], cuts=cuts)
    assert len(parts) == 2 and cuts == (set(), set())
    assert all(max(l['end'] for l in w['lines']) - w['lines'][0]['start'] <= planner.CAP for w in parts)


@pytest.mark.asyncio
@pytest.mark.parametrize('cohesion', [False, True])
async def test_near_incompressible_text_falls_back_to_main_budget(monkeypatch, caplog, cohesion):
    """A row the doubled estimate allows but the codec would store past the limits: that stretch gets main's cuts."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    size_check = scaled(monkeypatch)
    rng = random.Random(2918)
    segments = dinner_segments(lines=45, minutes=60)
    for segment in segments:
        segment['text'] = ' '.join(base64.b64encode(rng.randbytes(21)).decode() for _ in range(120))
    source = recording(segments=segments, data_protection_level='enhanced')
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    with caplog.at_level('INFO'):
        rows = await plan_rows(monkeypatch, groups, {'r': source}, cohesion=cohesion)
    assert 'event=v3_transcript_size_check outcome=fallback' in caplog.text
    assert 'event=v3_transcript_size_check outcome=replan' in caplog.text
    assert row_ids(rows) == ids(main_capped(groups[0]['lines'])) and len(rows) > 1
    assert all(f <= size_check.FIELD_LIMIT and d <= size_check.DOCUMENT_LIMIT for f, d in committed(rows, {}))


@pytest.mark.asyncio
async def test_fallback_never_shrinks_a_published_row(monkeypatch):
    """A stored open row longer than main's cut keeps all its lines when its stretch falls back to main's budget."""
    from utils.conversations.v3 import size_check

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    rng = random.Random(7)
    segments = dinner_segments(lines=90, minutes=60)
    for segment in segments[70:]:
        segment['text'] = ' '.join(base64.b64encode(rng.randbytes(21)).decode() for _ in range(120))
    source = recording(segments=segments[:70], data_protection_level='enhanced')
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    (published,) = await plan_rows(monkeypatch, groups, {'r': source})
    assert len(published['transcript_segments']) == 70 > len(main_capped(groups[0]['lines'])[0])
    published = {**published, 'status': 'in_progress'}
    source = recording(segments=segments, data_protection_level='enhanced')
    source['claims'] = [{'conversation_id': published['id'], **claim} for claim in published['_v3_claims']['r']]
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    rows = await plan_rows(monkeypatch, groups, {'r': source}, {published['id']: published})
    same = next(row for row in rows if row['id'] == published['id'])
    assert [s['id'] for s in same['transcript_segments']] == [s['id'] for s in segments[:70]]
    assert [s['id'] for row in rows if row is not same for s in row['transcript_segments']] == [
        s['id'] for s in segments[70:]
    ]
    assert all(f <= size_check.FIELD_LIMIT and d <= size_check.DOCUMENT_LIMIT for f, d in committed(rows, {}))


@pytest.mark.asyncio
async def test_matched_prior_with_a_large_retained_overview_stores(monkeypatch):
    """Round-3 review: a longer row inherits an unlocked prior's large overview; the size check keeps it storable."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    size_check = scaled(monkeypatch)
    source = recording(segments=dinner_segments(lines=70))
    groups = outline.stretches([source], NOW + timedelta(hours=4))
    rng = random.Random(3)
    prior = {
        'id': 'prior',
        'v3_derived': True,
        'status': 'in_progress',
        'kind': 'conversation',
        'started_at': NOW,
        'finished_at': NOW + timedelta(seconds=5),
        'data_protection_level': 'standard',
        'structured': {'title': 'Dinner', 'overview': base64.b64encode(rng.randbytes(60000)).decode()[:70000]},
        'transcript_segments': [],
    }
    rows = await plan_rows(monkeypatch, groups, {'r': source}, {'prior': prior})
    assert rows[0]['id'] == 'prior' and rows[0]['structured']['overview'] == prior['structured']['overview']
    assert [s['id'] for row in rows for s in row['transcript_segments']] == [
        s['id'] for s in source['transcript_segments']
    ]
    for field, document in committed(rows, {'prior': prior}):
        assert field <= size_check.FIELD_LIMIT and document <= size_check.DOCUMENT_LIMIT


@pytest.mark.asyncio
async def test_sibling_that_inherits_a_large_prior_stores(monkeypatch, caplog):
    """Round-4 review: a resumed topic that now joins frees a prior; the later window that takes it inherits its
    large overview. The size check sees that final row and plans the stretch with main's budget."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    size_check = scaled(monkeypatch)
    source = recording(segments=dinner_segments(lines=105, minutes=60), claims=[])
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    lines = groups[0]['lines']
    topics = [[entry(), entry(31, resumes_previous=True), entry(61, title='Another subject')]]

    def prior(cid, first, last, overview):
        return {
            'id': cid,
            'v3_derived': True,
            'status': 'in_progress',
            'kind': 'conversation',
            'started_at': lines[first]['start'],
            'finished_at': lines[last]['end'],
            'data_protection_level': 'standard',
            'structured': {'title': cid, 'overview': overview},
            'transcript_segments': [],
        }

    rng = random.Random(5)
    big = base64.b64encode(rng.randbytes(size_check.DOCUMENT_LIMIT)).decode()[: size_check.DOCUMENT_LIMIT * 9 // 10]
    existing = {'p': prior('p', 0, 0, 'short'), 'q': prior('q', 40, 70, big)}
    with caplog.at_level('INFO'):
        rows = await plan_rows(monkeypatch, groups, {'r': source}, existing, outlines=topics)
    main = await main_rows(monkeypatch, groups, {'r': source}, existing, outlines=topics)
    assert 'event=v3_transcript_size_check outcome=replan' in caplog.text  # q's row with 45 lines would not store
    assert [r['id'] for r in rows][:2] == ['p', 'q'] and row_ids(rows) == row_ids(main)
    for field, document in committed(rows, existing):
        assert field <= size_check.FIELD_LIMIT and document <= size_check.DOCUMENT_LIMIT


def provenance_segments(count, scope, label, offset=0.0):
    """Lines with a stable original batch unit and label; segment ids repeat across recordings."""
    rng = random.Random(scope)
    return [
        {
            'id': f's{i}',
            'text': ' '.join(rng.choice(['alpha', 'beta', 'gamma', 'delta', 'kappa']) for _ in range(12)),
            'speaker': f'SPEAKER_{label:02d}',
            'speaker_id': label,
            'is_user': False,
            'start': offset + 20.0 * i,
            'end': offset + 20.0 * i + 15,
            'provider_speaker': {'provider': 'soniox', 'id': label, 'scope': scope, 'timing_store': 'batch'},
        }
        for i in range(count)
    ]


@pytest.mark.asyncio
async def test_recordings_that_reuse_segment_ids_never_share_a_row(monkeypatch):
    """Round-5 review: the timing fallback binds labels by segment id, so a row holding two recordings that reuse
    ids would rebind one unit's labels. The evidence budget cuts before a repeated id; every binding is kept."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    first = recording('a', segments=provenance_segments(32, 'final:batch:unit-a', 1))
    second = recording('b', at=NOW + timedelta(seconds=650), segments=provenance_segments(32, 'final:batch:unit-b', 2))
    groups = outline.stretches([first, second], NOW + timedelta(hours=2))
    assert len(groups) == 1 and len(groups[0]['lines']) == 64
    rows = await plan_rows(monkeypatch, groups, {'a': first, 'b': second})
    assert [len(row['transcript_segments']) for row in rows] == [32, 32]
    found = placements(rows)
    assert len(found) == 64
    assert {key[1] < NOW.timestamp() + 650 for key, value in found.items() if value[1] == 'final:batch:unit-a'} == {
        True
    }
    assert sum(value[1:3] == ('final:batch:unit-b', 2) for value in found.values()) == 32


def entropy_text(rng, words):
    return ' '.join(base64.b64encode(rng.randbytes(15)).decode() for _ in range(words))


@pytest.mark.asyncio
async def test_evidence_only_sidecars_keep_falls_back_to_main_cuts(monkeypatch, caplog):
    """Round-8 review: two sources whose per-line evidence has no timing stamps (only per-segment sidecars keep it,
    up to MAX_SEGMENTS per row). A longer row would lose it; validation on the final bytes falls back to main's cuts,
    and every line keeps its placement (470/470 at full scale, 48/48 here)."""
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    rng = random.Random(470)

    def source(cid, at, label):
        segments = provenance_segments(24, 'unused', label)
        for segment in segments:
            segment['text'] = entropy_text(rng, 61)
            segment['id'] = f'{cid}-{segment["id"]}'
            segment['provider_speaker'] = {'provider': 'soniox', 'id': label}  # no unit, no timing store
        return recording(cid, at=at, segments=segments)

    first, second = source('a', NOW, 1), source('b', NOW + timedelta(seconds=490), 2)
    groups = outline.stretches([first, second], NOW + timedelta(hours=2))
    assert len(groups) == 1 and len(groups[0]['lines']) == 48
    with caplog.at_level('INFO'):
        rows = await plan_rows(monkeypatch, groups, {'a': first, 'b': second})
    main = await main_rows(monkeypatch, groups, {'a': first, 'b': second})
    assert 'evidence_kept=False' in caplog.text
    # Rejected candidates are encoded quietly: no speaker-grouping fallback telemetry, as on main.
    assert 'from=speaker_grouping' not in caplog.text and 'outcome=evidence_dropped' not in caplog.text
    assert row_ids(rows) == row_ids(main)
    found = placements(rows)
    assert len(found) == 48 and all(value[0] == 'soniox' for value in found.values())


@pytest.mark.asyncio
@pytest.mark.parametrize('failures', [1, 99])
async def test_sidecar_failure_during_the_check_is_never_cached(monkeypatch, failures):
    """Round-8 review: a sidecar encryption failure confined to the check. Once: the retry's bytes are cached with
    every placement. Every check: no degraded bytes are ever cached; the commit's own encode keeps every placement
    (80/80 at full scale, 8/8 here)."""
    from types import SimpleNamespace

    from database.conversations_v3_row_codec import CHECKED_ENCODING
    from utils.conversations import speaker_grouping_storage
    from utils.conversations.v3 import size_check

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    real = speaker_grouping_storage.encryption
    failing = [False]

    def encrypt(payload, uid):
        if failing[0]:
            raise RuntimeError('transient')
        return real.encrypt(payload, uid)

    monkeypatch.setattr(speaker_grouping_storage, 'encryption', SimpleNamespace(encrypt=encrypt, decrypt=real.decrypt))
    sizes = size_check.sizes
    calls = []

    def flaky(uid, row, prior):
        calls.append(1)
        failing[0] = len(calls) <= failures
        try:
            return sizes(uid, row, prior)
        finally:
            failing[0] = False

    monkeypatch.setattr(size_check, 'sizes', flaky)
    source = recording(segments=dinner_segments(lines=8, minutes=8), data_protection_level='enhanced')
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    (row,) = await plan_rows(monkeypatch, groups, {'r': source})
    assert (CHECKED_ENCODING in row) is (failures == 1)
    found = placements([row])  # the carried bytes, or the commit's own encode when nothing was cached
    assert len(found) == 8 and all(value[1] is not None for value in found.values())


def test_staged_sizes_measure_field_values_exactly_and_name_the_rejected_row():
    """Round-9 review: Firestore bounds a field's value (storage size), not a one-field document. A source-shaped
    update with a 1,048,257 B value in a 1,048,452 B document stores; one past 1,048,487 B is refused before it is
    sent, with Firestore's size message and the rejected row's id for the one-seed size quarantine."""
    from database import conversations_v3 as store
    from database.conversations_v3_row_codec import HARD_FIELD_LIMIT, guard_staged, staged_sizes
    from utils.conversations.v3 import service

    path = 'users/u/conversations/rec-1'
    near = {'transcript_segments': 'x' * 1_048_256, 'v3_pending': True}
    field, document = staged_sizes(near, path)
    assert field == 1_048_257 and document <= 1024 * 1024
    guard_staged(near, path)  # stores
    over = {**near, 'transcript_segments': 'x' * HARD_FIELD_LIMIT}
    with pytest.raises(Exception) as rejected:
        guard_staged(over, path)
    assert store.size_error(rejected.value) == 'document'
    assert service.size_error_document(rejected.value) == 'rec-1'


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['sidecar_fault', 'timing_write'])
async def test_codec_faults_and_telemetry_follow_the_written_payload(monkeypatch, caplog, case):
    """Round-10/11 reviews. sidecar_fault: the primary sidecar's encryption fails once inside the check; the faulted
    bytes (placements kept by the timing fallback, shadow predictions lost) are never cached, the retry's are, with
    every prediction (main 10/10). timing_write: a healthy row past the sidecar capacity stores compact timing
    evidence; main reports that fallback once for its write. Planning twice (as adoption replans, the first plan
    discarded) reports nothing; the write that lands reports it once."""
    import time
    from types import SimpleNamespace

    from database import conversations as stored
    from database.conversations_v3_row_codec import CHECKED_ENCODING
    from utils.conversations import speaker_grouping_storage

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    count = 10 if case == 'sidecar_fault' else 30  # 30 > MAX_SEGMENTS / 10: the timing fallback
    segments = dinner_segments(lines=count, minutes=10)
    for segment in segments:
        segment['speaker_grouping_shadow'] = {'cluster': 'c1', 'confidence': 0.9}
        segment['speaker_grouping_shadow_expires_at'] = time.time() + 3600
    real = speaker_grouping_storage.encryption
    calls = []

    def encrypt(payload, uid):
        calls.append(1)
        if case == 'sidecar_fault' and len(calls) == 1:
            raise RuntimeError('transient')
        return real.encrypt(payload, uid)

    monkeypatch.setattr(speaker_grouping_storage, 'encryption', SimpleNamespace(encrypt=encrypt, decrypt=real.decrypt))
    source = recording(segments=segments)
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    from database.conversations_v3_row_codec import report_written

    with caplog.at_level('INFO'):
        await plan_rows(monkeypatch, groups, {'r': source})  # discarded, like a plan adoption replaces
        (row,) = await plan_rows(monkeypatch, groups, {'r': source})
        planned = caplog.text.count('event=speaker_grouping_storage outcome=evidence_dropped')
        report_written([row], {row['id']})  # the commit, after this row's write succeeded
    encoded = row[CHECKED_ENCODING]
    read = deepcopy(
        stored.decode_transcript_segments_blob(
            'u', encoded['transcript_segments'], bool(encoded.get('transcript_segments_compressed'))
        )
    )
    assert speaker_grouping_storage.reveal_segments(read, 'u', report_rejection=False)
    events = caplog.text.count('event=speaker_grouping_storage outcome=evidence_dropped')
    assert planned == 0
    if case == 'sidecar_fault':
        assert sum('speaker_grouping_shadow' in s for s in read) == 10 and events == 0
    else:
        assert sum('provider_speaker' in s for s in read) == 30 and events == 1


@pytest.mark.asyncio
async def test_every_row_is_checked_once_off_the_event_loop(monkeypatch):
    import threading

    from utils.conversations.v3 import size_check

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    scaled(monkeypatch)
    encodes = []
    real = size_check.encode_row
    monkeypatch.setattr(
        size_check,
        'encode_row',
        lambda *args, **kwargs: encodes.append(threading.current_thread() is threading.main_thread())
        or real(*args, **kwargs),
    )
    source = recording(segments=dinner_segments(lines=140, minutes=60))
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    rows = await plan_rows(monkeypatch, groups, {'r': source})
    assert len(encodes) == len(rows) and not any(encodes)


def test_finish_stamp_follows_the_cut_to_its_card_once():
    """Dual-card Finish: A's window carries A's stamp; B's own card, from an unstamped request, carries none."""
    stamp = {'at': NOW, 'path': 'newer_dual'}
    a = recording('a', finished_at=NOW + timedelta(seconds=10), v3_manual_end=True, **{FINISH_WINDOW_FIELD: 'window'})
    a[FINISH_STAMP_FIELD] = stamp
    later = NOW + timedelta(minutes=10)
    b = recording('b', later, finished_at=later + timedelta(seconds=10), v3_manual_end=True)
    b[FINISH_RECORDING_FIELD] = True
    prior = {'id': 'window', 'started_at': NOW, 'finished_at': NOW + timedelta(seconds=10)}

    def built(row, existing=None):
        group = outline.stretches([row], row['finished_at'] + timedelta(seconds=1))[0]
        return planner.build('u', planner.windows([group], [[entry()]])[0], {row['id']: row}, existing)

    window = built(a, prior)
    assert window['id'] == 'window' and window[FINISH_WINDOW_FIELD] == 'window'
    assert window[FINISH_STAMP_FIELD] == stamp
    b_card = built(b)
    assert b_card['manual_end'] is True and b_card[FINISH_WINDOW_FIELD] == b_card['id']
    assert FINISH_STAMP_FIELD not in b_card
    # A later Finish stamp on the same source never replaces the one the card already carries.
    a[FINISH_STAMP_FIELD] = {'at': NOW + timedelta(minutes=1), 'path': 'tail'}
    assert built(a, window)[FINISH_STAMP_FIELD] == stamp


def test_a_rebuilt_row_keeps_a_segment_the_final_pass_split_without_duplicating_it():
    from utils.conversations.final_pass_split import split_segment_id

    line = {'id': 's1', 'text': 'one two three four five six', 'start': 0, 'end': 10, 'is_user': True}
    row = recording(segments=[line])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    window = planner.windows([group], [[entry()]])[0]
    built = planner.build('u', window, {'r': row})
    first = {**built['transcript_segments'][0], 'text': 'one two three', 'end': 5}
    second = {**first, 'id': split_segment_id('s1', 1), 'text': 'four five six', 'start': 5, 'end': 10}
    published = {**built, 'transcript_segments': [first, second], 'status': 'completed', 'v3_locked': True}
    assert not planner.is_unlocked(published)
    rebuilt = planner.build('u', window, {'r': row}, published)
    assert [s['text'] for s in rebuilt['transcript_segments']] == ['one two three', 'four five six']
    assert planner._holds_line(published, window['lines'][0])


def test_a_split_line_replanned_under_a_new_id_is_not_appended_again():
    from utils.conversations.final_pass_split import split_segment_id

    text = 'we should ship the speaker fix on friday morning'
    row = recording(segments=[{'id': 'new-id', 'text': text, 'start': 0, 'end': 10, 'is_user': True}])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    window = planner.windows([group], [[entry()]])[0]
    built = planner.build('u', window, {'r': row})
    base = {**built['transcript_segments'][0], 'id': 'old-id'}
    first = {**base, 'text': 'we should ship the speaker', 'end': 5}
    second = {**base, 'id': split_segment_id('old-id', 1), 'text': 'fix on friday morning', 'start': 5, 'end': 10}
    published = {**built, 'transcript_segments': [first, second], 'status': 'completed'}
    rebuilt = planner.build('u', window, {'r': row}, published)
    assert [s['text'] for s in rebuilt['transcript_segments']] == [
        'we should ship the speaker',
        'fix on friday morning',
    ]


def test_late_sync_speech_between_a_finished_cards_concurrent_lines_stays_one_card():
    # Production 2026-12-01: an older talk synced from one phone landed after a finished card from another phone,
    # recorded at the same time, had spent its one late rewrite. The late file's turns alternate with that card's
    # turns. Each of the card's lines used to close the late run, so every late turn became a card of its own
    # (11 cards of about 10 s). A line of another recording is concurrent speech, not a boundary of the late file.
    live_segments = [{'id': f'l{i}', 'text': 'live turn', 'start': 20 * i, 'end': 20 * i + 10} for i in range(12)]
    sync_segments = [{'id': f's{i}', 'text': 'late turn', 'start': 20 * i + 10, 'end': 20 * i + 20} for i in range(11)]
    live = recording('live', segments=live_segments)
    sync = recording('sync', segments=sync_segments)
    groups = outline.stretches([live, sync], NOW + timedelta(hours=1))
    card = {
        'id': 'card',
        'status': 'completed',
        'v3_derived': True,
        'v3_recording_ids': ['live'],
        'v3_rewrites': 1,
        'started_at': NOW,
        'finished_at': NOW + timedelta(seconds=230),
        'transcript_segments': deepcopy(live_segments),
    }
    recordings = {
        'live': {'claims': [{'conversation_id': 'card', 'start': NOW, 'end': NOW + timedelta(seconds=230)}]},
        'sync': {'claims': []},
    }
    kept = planner.preserve_finished_windows(
        planner.windows(groups, [[entry()] for _ in groups]), {'card': card}, recordings
    )
    late = [w for w in kept if not w.get('existing_id')]
    assert [w.get('existing_id') for w in kept if w.get('existing_id')] == ['card']
    assert len(late) == 1
    assert [line['segment']['id'] for line in late[0]['lines']] == [f's{i}' for i in range(11)]


def test_a_finished_cards_line_on_the_same_recording_still_splits_late_speech():
    # Late turns on either side of a finished card's own audio on that recording stay apart: the card's claim sits
    # between them.
    segments = [{'id': f'x{i}', 'text': 'turn', 'start': 20 * i, 'end': 20 * i + 10} for i in range(3)]
    groups = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=1))
    card = {
        'id': 'card',
        'status': 'completed',
        'v3_recording_ids': ['r'],
        'started_at': NOW + timedelta(seconds=20),
        'finished_at': NOW + timedelta(seconds=30),
        'transcript_segments': [{'id': 'x1', 'text': 'turn', 'start': 0.0, 'end': 10.0}],
    }
    recordings = {
        'r': {
            'claims': [
                {'conversation_id': 'card', 'start': NOW + timedelta(seconds=20), 'end': NOW + timedelta(seconds=30)}
            ]
        }
    }
    kept = planner.preserve_finished_windows(
        planner.windows(groups, [[entry()] for _ in groups]), {'card': card}, recordings
    )
    assert [(w.get('existing_id'), [line['segment']['id'] for line in w['lines']]) for w in kept] == [
        (None, ['x0']),
        ('card', ['x1']),
        (None, ['x2']),
    ]
