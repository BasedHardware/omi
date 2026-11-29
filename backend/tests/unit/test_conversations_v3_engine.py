"""Synthetic recorded-clock contracts; no model calls or customer fixtures."""

from copy import deepcopy
import base64
from datetime import datetime, timedelta, timezone
import json
import random
import zlib

import pytest

from database import conversations as conversations_db
from utils.conversations.speaker_grouping_storage import FIELD as GROUPING_SIDECAR, protect_segments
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


@pytest.mark.parametrize('kind', ['media', 'background'])
@pytest.mark.parametrize('enabled,expected_hidden', [(True, False), (False, True)])
def test_manual_end_visibility_preserves_media_and_background_classification(kind, enabled, expected_hidden):
    row = recording(finished_at=NOW + timedelta(seconds=10), v3_manual_end=True)
    group = outline.stretches([row], NOW + timedelta(seconds=11))[0]
    built = planner.build(
        'u', planner.windows([group], [[entry(kind=kind)]])[0], {'r': row}, manual_end_home_visible=enabled
    )
    assert built['manual_end'] is True and built['home_hidden'] is expected_hidden
    assert built['kind'] == built['outline_kind'] == kind
    assert built['home_hidden_reason'] == ('media' if kind == 'media' else 'background_wearer_recognized')

    # Rebuilding a retained row can lack the cut on this pass. The row still owns the manual end.
    window = planner.windows([group], [[entry(kind=kind)]])[0]
    window['manual_end'] = False
    rebuilt = planner.build('u', window, {'r': row}, built, manual_end_home_visible=enabled)
    assert rebuilt['manual_end'] is True and rebuilt['home_hidden'] is expected_hidden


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


def test_manual_end_without_speech_creates_no_window():
    row = recording(finished_at=NOW, v3_manual_end=True)
    row['transcript_segments'] = []
    assert planner.windows(outline.stretches([row], NOW), []) == []


@pytest.mark.parametrize(
    'recognized,words,expected_hidden', [(False, 150, False), (True, 150, True), (False, 149, True)]
)
def test_background_visibility_requires_wearer_recognition(recognized, words, expected_hidden):
    row = recording(segments=[{'id': 's', 'text': 'speech ' * words, 'start': 0, 'end': 10, 'is_user': recognized}])
    group = outline.stretches([row], NOW + timedelta(hours=1))[0]
    result = planner.build('u', planner.windows([group], [[entry(kind='background')]])[0], {'r': row})
    assert result['home_hidden'] is expected_hidden
    assert result['kind'] == ('background' if recognized else 'conversation')
    assert result['home_hidden_reason'] == (
        'background_wearer_recognized'
        if recognized
        else 'wearer_recognition_uncertain' if words >= 150 else 'below_word_minimum'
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


def stored_field_bytes(row, level):
    """Length of ``transcript_segments`` as the real derived-row writer stores it inline."""
    encoded = conversations_db._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage]
        {'id': row['id'], 'transcript_segments': deepcopy(row['transcript_segments'])}, 'u', level, allow_offload=False
    )
    return len(encoded['transcript_segments'])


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
    """main's estimate cut (no ownership), the reference the gate falls back to."""
    parts, offset = [], 0
    sizes = [planner._transcript_bytes(line) for line in lines]  # pyright: ignore[reportPrivateUsage]
    remaining = sum(sizes)
    while (
        remaining > planner.TRANSCRIPT_BUDGET
        or max(line['end'] for line in lines[offset:]) - lines[offset]['start'] > planner.CAP
    ):
        limit = lines[offset]['start'] + planner.CAP
        cut, latest, size = None, lines[offset]['end'], sizes[offset]
        for i in range(offset + 1, len(lines)):
            if latest > limit:
                break
            cut = i
            if size + sizes[i] > planner.TRANSCRIPT_BUDGET:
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


def gated(lines, memo=None):
    """``_capped`` with the real-size gate on, as the reconcile pass plans."""
    gate = planner.SizeGate(planner.stretch_key({'lines': lines}), {} if memo is None else memo)
    return planner._capped(lines, size_cap=True, gate=gate)  # pyright: ignore[reportPrivateUsage]


def ids(parts):
    return [[line['segment']['id'] for line in part] for part in parts]


def stretch_lines(segments, hours=3):
    (group,) = outline.stretches([recording(segments=segments)], NOW + timedelta(hours=hours))
    return group['lines']


def evidence_segments(count, words, seed=7):
    """High-entropy lines that each carry live speaker evidence; 257+ lines overflow the sidecar capacity."""
    rng = random.Random(seed)
    segments = []
    for i in range(count):
        text = ' '.join(base64.b64encode(rng.randbytes(21)).decode() for _ in range(words))
        segments.append(
            {
                'id': f'{rng.getrandbits(128):032x}',
                'text': text,
                'speaker': 'SPEAKER_01',
                'speaker_id': 1,
                'is_user': False,
                'start': i * 10.0,
                'end': i * 10.0 + 9,
                'translations': [{'lang': 'es', 'text': text[:200]}],
                'provider_speaker': {'provider': 'deepgram', 'id': 1, 'scope': f'live:{i:06d}', 'timing_store': 'live'},
            }
        )
    return segments


@pytest.mark.parametrize('cohesion', [False, True])
def test_normal_long_speech_is_not_cut_by_the_size_cap(monkeypatch, cohesion):
    """A 65-minute, 702-line conversation stores far under the field limit; main's estimate cut it near line 400."""
    segments = dinner_segments()
    source = recording(segments=segments)
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    assert len(main_capped(groups[0]['lines'])) == 2
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    (window,) = planner.windows(groups, [[entry()]], cohesion=cohesion, gate_memo={})
    assert len(window['lines']) == len(segments)
    row = planner.build('u', window, {'r': source})
    for level in ('standard', 'enhanced'):
        assert stored_field_bytes(row, level) < planner.REAL_SIZE_BUDGET


def test_size_gate_measures_the_writer_encoding():
    """The gate's measure is the writer's enhanced field (sidecars included), so it bounds both levels."""
    source = recording(segments=dinner_segments())
    (window,) = planner.windows(outline.stretches([source], NOW + timedelta(hours=2)), [[entry()]], gate_memo={})
    row = planner.build('u', window, {'r': source})
    protected = deepcopy(row['transcript_segments'])
    protect_segments(protected, 'u')
    assert not any('provider_speaker' in s for s in protected)
    assert sum(len(s.get(GROUPING_SIDECAR) or '') for s in protected) > 10_000
    measured = planner._stored_transcript_bytes(window['lines'])  # pyright: ignore[reportPrivateUsage]
    assert measured == planner._stored_transcript_bytes(window['lines'])  # pyright: ignore[reportPrivateUsage]
    assert abs(stored_field_bytes(row, 'enhanced') - measured) <= measured // 100
    assert stored_field_bytes(row, 'standard') < measured // 2


def test_window_over_the_real_budget_is_cut_exactly_as_main():
    lines = stretch_lines(evidence_segments(257, 58))
    assert planner._stored_transcript_bytes(lines) > planner.REAL_SIZE_BUDGET  # pyright: ignore[reportPrivateUsage]
    expected = ids(main_capped(lines))
    assert len(expected) > 1
    assert ids(planner._capped(lines, size_cap=True)) == expected  # pyright: ignore[reportPrivateUsage]


def test_gated_window_stays_storable_after_its_subset_regains_evidence():
    """257 lines drop evidence at sidecar capacity; a routed 256-line subset restores it and grows."""
    segments = evidence_segments(257, 23)
    source = recording(segments=segments)
    groups = outline.stretches([source], NOW + timedelta(hours=3))
    assert len(main_capped(groups[0]['lines'])) > 1
    (window,) = planner.windows(groups, [[entry()]], gate_memo={})
    assert len(window['lines']) == 257
    subset = {**window, 'lines': window['lines'][1:]}
    whole = stored_field_bytes(planner.build('u', window, {'r': source}), 'enhanced')
    restored = stored_field_bytes(planner.build('u', subset, {'r': source}), 'enhanced')
    assert whole <= planner.REAL_SIZE_BUDGET < restored  # the capacity transition the gate must absorb
    assert restored < FIELD_LIMIT * 2 // 3


def sidecar_fixture():
    """256 lines (within sidecar capacity) whose estimate cuts but whose stored field is small."""
    segments = dinner_segments(lines=256, minutes=60)
    for segment in segments:
        segment['text'] = ' '.join([segment['text']] * 12)
    return stretch_lines(segments)


@pytest.mark.parametrize('path', ['sidecar', 'timing'])
@pytest.mark.parametrize('fault', ['measure', 'raise', 'plaintext', 'non_string'])
def test_size_probe_failure_falls_back_to_main_cut(monkeypatch, path, fault):
    """Any probe failure but capacity, in the sidecar or the timing fallback (702 lines), keeps main's cut."""
    from utils.conversations import speaker_grouping_storage

    lines = sidecar_fixture() if path == 'sidecar' else stretch_lines(dinner_segments())
    assert len(gated(lines)) == 1
    expected = ids(main_capped(lines))
    assert len(expected) > 1
    if fault == 'measure':

        def boom(*_args, **_kwargs):
            raise RuntimeError('probe')

        monkeypatch.setattr(planner, 'protect_segments', boom)
    else:
        result = {'raise': None, 'plaintext': 'same', 'non_string': b'bytes'}[fault]

        def encrypt(payload, _uid):
            if result is None:
                raise RuntimeError('encrypt')
            return payload if result == 'same' else result

        monkeypatch.setattr(speaker_grouping_storage.encryption, 'encrypt', encrypt)
    assert ids(gated(lines)) == expected


def test_timing_probe_failure_keeps_a_resumed_topic_separate(monkeypatch):
    from utils.conversations import speaker_grouping_storage

    groups = outline.stretches([recording(segments=dinner_segments())], NOW + timedelta(hours=2))
    entries = [[entry(), entry(351, resumes_previous=True)]]
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    assert len(planner.windows(groups, entries, gate_memo={})) == 1
    monkeypatch.setattr(speaker_grouping_storage.encryption, 'encrypt', lambda payload, _uid: payload)
    assert [len(w['lines']) for w in planner.windows(groups, entries, gate_memo={})] == [350, 352]
    assert [len(w['lines']) for w in planner.windows(groups, entries)] == [350, 352]  # main, no gate


def test_size_probe_is_independent_of_wall_time(monkeypatch):
    """Shadow predictions get a fresh expiry when stored; the probe's copy uses a fixed one."""
    from utils.conversations import speaker_grouping_storage

    lines = sidecar_fixture()
    for index, line in enumerate(lines):
        line['segment'].pop('provider_speaker')  # within sidecar capacity: the expiry is encrypted and stored
        line['segment']['speaker_grouping_shadow'] = {'cluster': f'c{index % 7}', 'confidence': 0.87}
    probe = deepcopy([line['segment'] for line in lines])
    protect_segments(probe, 'u')
    assert all(isinstance(segment.get(GROUPING_SIDECAR), str) for segment in probe)
    measured = []
    for clock in (1_700_000_000.5, 1_799_999_999.123456):
        monkeypatch.setattr(speaker_grouping_storage.time, 'time', lambda clock=clock: clock)
        measured.append(
            (planner._stored_transcript_bytes(lines), ids(gated(lines)))
        )  # pyright: ignore[reportPrivateUsage]
    assert measured[0] == measured[1]
    assert len(measured[0][1]) == 1


@pytest.mark.parametrize('cohesion', [False, True])
def test_size_probes_are_bounded_per_stretch(monkeypatch, cohesion):
    """A 3,000-line overflow within 89 minutes: windows over 2,000 lines are cut as main, at most 2 probes."""
    calls = []
    real = planner._stored_transcript_bytes  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(planner, '_stored_transcript_bytes', lambda lines: calls.append(len(lines)) or real(lines))
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    groups = outline.stretches([recording(segments=dinner_segments(lines=3000, minutes=89))], NOW + timedelta(hours=2))
    assert len(groups) == 1 and len(groups[0]['lines']) == 3000
    planned = planner.windows(groups, [[entry(), entry(1501, resumes_previous=True)]], cohesion=cohesion, gate_memo={})
    assert len(calls) <= planner.PROBE_LIMIT
    assert all(count <= planner.PROBE_MAX_LINES for count in calls)
    assert sum(len(w['lines']) for w in planned) == 3000


def test_ineligible_resumed_merge_is_not_probed(monkeypatch):
    calls = []
    monkeypatch.setattr(planner, '_stored_transcript_bytes', lambda lines: calls.append(len(lines)) or 1)
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    groups = outline.stretches([recording(segments=dinner_segments())], NOW + timedelta(hours=2))
    planned = planner.windows(groups, [[entry(), entry(351, resumes_previous=True, kind='media')]], gate_memo={})
    assert [len(w['lines']) for w in planned] == [350, 352] and calls == []


def custody_sources():
    """Round-2 review counterexample: four fresh 256-line enhanced recordings, then a linked 960-line one.

    Each fresh line shares its batch scope with a linked line stamped with the other timing store. Over
    the whole window the conflicting units drop; once ownership routes the linked lines to their finished
    row, the fresh rest regains one timing unit per line.
    """
    rng = random.Random(10)
    fresh, linked = [], []
    for i in range(1024):
        scope = 'final:batch:' + base64.b64encode(rng.randbytes(64)).decode()
        fresh.append((f'{rng.getrandbits(128):032x}', 'word ' + base64.b64encode(rng.randbytes(24)).decode(), scope))
        other = (f'{rng.getrandbits(128):032x}', 'other ' + base64.b64encode(rng.randbytes(24)).decode(), scope)
        if i < 960:
            linked.append(other)

    def source(cid, at, lines, speaker, store):
        segments = [
            {
                'id': sid,
                'text': text,
                'speaker': f'SPEAKER_{speaker:02d}',
                'speaker_id': speaker,
                'is_user': False,
                'start': 3.0 * j,
                'end': 3.0 * j + 2,
                'provider_speaker': {'provider': 'soniox', 'id': speaker, 'scope': scope, 'timing_store': store},
            }
            for j, (sid, text, scope) in enumerate(lines)
        ]
        return recording(cid, at=at, segments=segments, data_protection_level='enhanced')

    recordings = {
        f'f{k}': source(f'f{k}', NOW + timedelta(seconds=768 * k), fresh[256 * k : 256 * (k + 1)], 1, 'batch')
        for k in range(4)
    }
    at = NOW + timedelta(seconds=3072)
    recordings['L'] = source('L', at, linked, 2, 'sync')
    (group,) = outline.stretches([recordings['L']], at + timedelta(hours=3))
    locked = planner.build('u', {**entry(), 'lines': group['lines'], 'finished': True, 'manual_end': False}, recordings)
    locked.update(id='locked', status='completed')
    recordings['L']['claims'] = [{'conversation_id': 'locked', **claim} for claim in locked['_v3_claims']['L']]
    return recordings, {'locked': locked}


@pytest.mark.asyncio
async def test_gate_widened_row_that_would_not_store_is_written_with_main_cuts(monkeypatch, caplog):
    from database import conversations_v3_row_codec as row_codec
    from utils.conversations.v3 import service, size_gate, visibility
    from utils.conversations.v3.outline import SILENCE

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    monkeypatch.setattr(visibility, 'hydrate_recognition', lambda *_args: None)
    recordings, existing = custody_sources()
    groups = outline.stretches(list(recordings.values()), NOW + timedelta(hours=4))
    ownership = planner.Ownership(existing, recordings)

    def fresh(memo):
        planned = planner.windows(groups, [[entry()]], ownership=ownership, gate_memo=memo)
        routed = planner.preserve_finished_windows(planned, existing, recordings, ownership=ownership)
        return [w for w in routed if not w.get('existing_id')]

    (widened,) = fresh({})  # the probe of the whole window fits; ownership then routes the linked lines away
    assert len(widened['lines']) == 1024 and widened[planner.SIZE_GATE_FIELD]
    assert row_codec.stored_size('u', planner.build('u', widened, recordings))[0] > size_gate.GATE_FIELD_LIMIT
    main = [ids([w['lines']])[0] for w in fresh(None)]
    assert len(main) > 1

    with caplog.at_level('INFO', logger=service.logger.name):
        rows = await service._plan_projection(  # pyright: ignore[reportPrivateUsage]
            'u',
            groups,
            [[entry()]],
            recordings,
            existing,
            {},
            derive=False,
            live=False,
            on_open=False,
            conversation_id=None,
            custom_timing=False,
            refine_locked=False,
            cohesion=False,
            silence_gap=SILENCE,
            owner_cuts=None,
            now=NOW + timedelta(hours=4),
            lock_delay=timedelta(minutes=5),
            run_id=None,
            first_open_gating=False,
        )
    assert 'event=v3_transcript_size_gate_fallback' in caplog.text
    assert [[s['id'] for s in row['transcript_segments']] for row in rows if row['id'] != 'locked'] == main
    for row in rows:
        field, document = row_codec.stored_size('u', row, existing.get(row['id']))
        assert field < FIELD_LIMIT and document < 1024 * 1024


def test_appending_speech_only_removes_cuts_main_would_make():
    """Every gate cut is one of main's cuts, and a cut once made stays put as speech is appended."""

    def cuts(parts):
        return {sum(map(len, parts[: i + 1])) for i in range(len(parts) - 1)}

    lines = stretch_lines(dinner_segments(lines=1300, minutes=60))
    previous = set()
    for count in range(700, len(lines) + 1, 150):
        prefix = lines[:count]
        made = cuts(planner._capped(prefix, size_cap=True))  # pyright: ignore[reportPrivateUsage]
        assert made <= cuts(main_capped(prefix))
        assert previous <= made
        previous = made
    assert previous


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('cohesion', [False, True])
def test_oversized_speech_splits_before_the_stored_field_passes_the_limit(monkeypatch, level, cohesion, caplog):
    rng = random.Random(2918)
    segments = dinner_segments(lines=450, minutes=60)
    for segment in segments:
        segment['text'] = ' '.join(base64.b64encode(rng.randbytes(21)).decode() for _ in range(120))
    source = recording(segments=segments, data_protection_level=level)
    groups = outline.stretches([source], NOW + timedelta(hours=2))
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'off')
    (whole,) = planner.windows(groups, [[entry()]], cohesion=cohesion, gate_memo={})
    assert stored_field_bytes(planner.build('u', whole, {'r': source}), level) > FIELD_LIMIT

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    with caplog.at_level('INFO', logger=planner.logger.name):
        planned = planner.windows(groups, [[entry()]], cohesion=cohesion, gate_memo={})
    assert 'event=v3_transcript_size_cap_split' in caplog.text
    assert ids(w['lines'] for w in planned) == ids(main_capped(groups[0]['lines']))
    rows = [planner.build('u', window, {'r': source}) for window in planned]
    assert [s['id'] for row in rows for s in row['transcript_segments']] == [s['id'] for s in segments]
    for row in rows:
        assert row['data_protection_level'] == level
        assert stored_field_bytes(row, level) < FIELD_LIMIT


def test_one_oversized_line_before_the_two_hour_cut_stays_atomic(monkeypatch):
    rng = random.Random(1)
    huge = base64.b64encode(rng.randbytes(600 * 1024)).decode()
    segments = [
        {'id': 'big', 'text': huge, 'start': 0, 'end': 10},
        {'id': 'a', 'text': 'one long turn past the two-hour mark', 'start': 15, 'end': 7215},
    ]
    source = recording(segments=segments)
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    planned = planner.windows(outline.stretches([source], NOW + timedelta(hours=3)), [[entry()]], gate_memo={})
    assert [[line['segment']['id'] for line in window['lines']] for window in planned] == [['big'], ['a']]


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
