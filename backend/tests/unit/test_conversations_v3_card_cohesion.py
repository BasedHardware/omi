"""One wear stretch, one card: a conversation's continuation that lands after its card locked joins that card
(``planner._join_trailing``, CONVERSATIONS_V3_ONE_STRETCH_MERGE).

Synthetic recorded-clock contracts; no model calls or customer fixtures.
"""

from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations.v3 import outline, planner

NOW = datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc)


def turns(count, *, every=30, start=0):
    return [
        {'id': f't{start + i * every}', 'text': f'turn {i}', 'start': start + i * every, 'end': start + i * every + 20}
        for i in range(count)
    ]


def plan(segments, *, kind='conversation', now=NOW + timedelta(hours=4), **extra):
    row = {'id': 'r', 'started_at': NOW, 'source': 'omi', 'recording': True, 'transcript_segments': segments}
    groups = outline.stretches([row], now)
    entry = {'first_line': 1, 'title': 'Twilio talk', 'line': 'A talk.', 'kind': kind, 'emoji': '💬', **extra}
    return planner.windows(groups, [[{**entry, 'people': [], 'sections': []}] for _ in groups])


def published(end=600, **extra):
    """A locked conversation card over 0..``end`` s: the rest of its stretch landed after it locked."""
    card = {
        'id': 'p',
        'status': 'completed',
        'v3_derived': True,
        'kind': 'conversation',
        'outline_kind': 'conversation',
        'v3_recording_ids': ['r'],
        'started_at': NOW,
        'finished_at': NOW + timedelta(seconds=end),
        'transcript_segments': [],
        'structured': {'title': 'Twilio talk'},
        **extra,
    }
    claims = {'r': {'claims': [{'conversation_id': 'p', 'start': card['started_at'], 'end': card['finished_at']}]}}
    return {'p': card}, claims


def cards(kept):
    return [(w.get('existing_id'), len(w['lines'])) for w in kept]


def test_continuation_after_a_locked_conversation_joins_it():
    existing, recordings = published()
    kept = planner.preserve_finished_windows(plan(turns(30)), existing, recordings, absorb_late=True)
    assert cards(kept) == [('p', 30)]
    assert kept[0].get('_absorbed_late')  # build grows the card's bounds to the joined speech


def test_switch_off_keeps_the_continuation_its_own_card(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_ONE_STRETCH_MERGE', 'off')
    existing, recordings = published()
    kept = planner.preserve_finished_windows(plan(turns(30)), existing, recordings, absorb_late=True)
    assert cards(kept) == [('p', 20), (None, 10)]


@pytest.mark.parametrize(
    'extra',
    [
        {'manual_end': True},
        {'kind': 'voice_work', 'outline_kind': 'voice_work'},
        {'kind': 'media', 'outline_kind': 'media'},
        # Wearer-uncertain background is listed as a conversation but stays its own card.
        {'kind': 'conversation', 'outline_kind': 'background'},
        {'deleted': True},
        {planner.SIZE_EXTENDED_FIELD: True},
    ],
)
def test_ended_dictation_media_background_and_deleted_cards_take_nothing(extra):
    existing, recordings = published(**extra)
    kept = planner.preserve_finished_windows(plan(turns(30)), existing, recordings, absorb_late=True)
    assert (None, 10) in cards(kept)


@pytest.mark.parametrize('kind', ['voice_work', 'media', 'background'])
def test_a_passive_or_dictation_tail_never_joins(kind):
    existing, recordings = published()
    kept = planner.preserve_finished_windows(plan(turns(30), kind=kind), existing, recordings, absorb_late=True)
    assert (None, 10) in cards(kept)


def test_a_window_the_outline_failed_to_plan_never_joins():
    # outline.fallback plans the whole stretch as one conversation; a later outline splits it, which a join would
    # prevent for good.
    existing, recordings = published()
    kept = planner.preserve_finished_windows(
        plan(turns(30), _outline_failed=True), existing, recordings, absorb_late=True
    )
    assert (None, 10) in cards(kept)


def test_a_tail_off_the_cards_clock_anchor_never_joins():
    # A card on an estimated (untrusted) clock takes late speech only on its own clock anchor (late_sync.can_prepend).
    existing, recordings = published()
    recordings['r']['capture_time_trust'] = 'untrusted'
    kept = planner.preserve_finished_windows(plan(turns(30)), existing, recordings, absorb_late=True)
    assert (None, 10) in cards(kept)


def test_a_card_on_a_sync_anchor_is_left_to_late_sync():
    # A device-clock sync card takes a later file only by late_sync.extend_tail's rules (a touching edge or a
    # same-device burst); a tail 10 s after it on that clock stays its own card, as on main.
    existing, recordings = published()
    recordings['r'].update(source='omi', clock='device', client_device_id='ios_test', sync_content_revision=1)
    kept = planner.preserve_finished_windows(plan(turns(30)), existing, recordings, absorb_late=True)
    assert (None, 10) in cards(kept)


def test_a_run_reaching_recent_speech_joins_none_of_it():
    # Its first lines are five minutes old, its last ones recent: joining the old half would leave the rest to open a
    # second card mid-recording, so the whole run stays the open tail.
    existing, recordings = published()
    windows = plan(turns(30), now=NOW + timedelta(seconds=1000))
    assert not windows[-1]['finished']
    kept = planner.preserve_finished_windows(
        windows, existing, recordings, absorb_late=True, now=NOW + timedelta(seconds=1000)
    )
    assert cards(kept) == [('p', 20), (None, 10)]


def test_live_tail_of_a_stretch_still_being_spoken_stays_open():
    existing, recordings = published()
    windows = plan(turns(30), now=NOW + timedelta(seconds=900))
    assert not windows[-1]['finished']
    kept = planner.preserve_finished_windows(windows, existing, recordings, absorb_late=True)
    assert (None, 10) in cards(kept)


def test_late_landed_tail_joins_before_its_window_finishes():
    # A sync landing after the card locked settles from its landing, so its window is still open; the speech is
    # old, so it joins now instead of opening a card that later locks beside this one.
    existing, recordings = published()
    windows = plan(turns(30), now=NOW + timedelta(seconds=900))
    assert not windows[-1]['finished']
    kept = planner.preserve_finished_windows(
        windows, existing, recordings, absorb_late=True, now=NOW + timedelta(seconds=900 + 600)
    )
    assert cards(kept) == [('p', 30)]


def test_recent_tail_of_an_open_window_stays_open():
    existing, recordings = published()
    windows = plan(turns(30), now=NOW + timedelta(seconds=900))
    kept = planner.preserve_finished_windows(
        windows, existing, recordings, absorb_late=True, now=NOW + timedelta(seconds=900)
    )
    assert (None, 10) in cards(kept)


def test_join_stops_at_the_ninety_minute_card_cap():
    # Turns every 60 s for 100 minutes: the card takes speech only up to 90 minutes from its start.
    existing, recordings = published(end=1200)
    kept = planner.preserve_finished_windows(plan(turns(100, every=60)), existing, recordings, absorb_late=True)
    [card] = [w for w in kept if w.get('existing_id') == 'p']
    assert max(line['end'] for line in card['lines']) - NOW <= planner.ONE_STRETCH_CAP
    assert any(not w.get('existing_id') for w in kept)


def test_join_never_runs_into_a_later_card():
    existing, recordings = published()
    later = {
        **existing['p'],
        'id': 'q',
        'started_at': NOW + timedelta(seconds=750),
        'finished_at': NOW + timedelta(seconds=900),
    }
    existing['q'] = later
    recordings['r']['claims'].append(
        {'conversation_id': 'q', 'start': later['started_at'], 'end': later['finished_at']}
    )
    kept = planner.preserve_finished_windows(plan(turns(30)), existing, recordings, absorb_late=True)
    [card] = [w for w in kept if w.get('existing_id') == 'p']
    assert max(line['end'] for line in card['lines']) <= later['started_at']


def test_join_never_crosses_a_silence_boundary():
    # A five-minute pause ends the stretch: the outline plans two windows and the later one is never joined.
    segments = turns(20) + turns(5, start=20 * 30 + 330)
    existing, recordings = published()
    kept = planner.preserve_finished_windows(plan(segments), existing, recordings, absorb_late=True)
    assert cards(kept) == [('p', 20), (None, 5)]
