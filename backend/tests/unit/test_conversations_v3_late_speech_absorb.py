"""Late speech joins the published card the outline planned it with (CONVERSATIONS_V3_ABSORB_LATE_SPEECH).

Synthetic recorded-clock contracts; no model calls or customer fixtures. The service-level path (claims,
bounds, segment offsets across passes) is in test_conversations_v3_claim_growth.
"""

from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations.v3 import late_absorb, outline, planner, service, visibility

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)


def plan():
    # One stretch, 30 turns 30 s apart (0..890 s), planned by the outline as one conversation.
    row = {
        'id': 'r',
        'started_at': NOW,
        'source': 'omi',
        'recording': True,
        'transcript_segments': [
            {'id': f't{i}', 'text': f'turn {i}', 'start': i * 30, 'end': i * 30 + 20, 'is_user': True}
            for i in range(30)
        ],
    }
    groups = outline.stretches([row], NOW + timedelta(hours=4))
    entry = {'first_line': 1, 'title': 'One talk', 'line': 'You talked.', 'kind': 'conversation', 'emoji': '💬'}
    return planner.windows(groups, [[{**entry, 'people': [], 'sections': []}]])


def published(**extra):
    # A finished card published from 300..600 s: the earlier turns synced late.
    card = {
        'id': 'p',
        'status': 'completed',
        'v3_derived': True,
        'kind': 'conversation',
        'outline_kind': 'conversation',
        'v3_recording_ids': ['r'],
        'started_at': NOW + timedelta(seconds=300),
        'finished_at': NOW + timedelta(seconds=600),
        'transcript_segments': [],
        'structured': {'title': 'Published'},
        **extra,
    }
    claims = {'r': {'claims': [{'conversation_id': 'p', 'start': card['started_at'], 'end': card['finished_at']}]}}
    return {'p': card}, claims


def starts(window):
    return [(line['start'] - NOW).total_seconds() for line in window['lines']]


def split(kept):
    retained = [w for w in kept if w.get('existing_id') == 'p']
    fresh = [w for w in kept if not w.get('existing_id')]
    return retained, fresh


@pytest.mark.parametrize('one_stretch', [True, False])
def test_late_speech_before_a_published_card_joins_it(monkeypatch, one_stretch):
    monkeypatch.setenv('CONVERSATIONS_V3_ONE_STRETCH_MERGE', 'on' if one_stretch else 'off')
    existing, recordings = published()
    kept = planner.preserve_finished_windows(plan(), existing, recordings, absorb_late=True)
    [card], fresh = split(kept)
    assert card.get('_absorbed_late') and card['existing_id'] == 'p'
    if one_stretch:
        # The finished stretch's continuation after the card joins it too (``planner._join_trailing``).
        assert starts(card) == [i * 30 for i in range(30)] and not fresh
    else:
        # Off: speech after the card's last published turn stays its own card.
        assert starts(card) == [i * 30 for i in range(20) if i * 30 + 20 <= 600]
        assert [s for w in fresh for s in starts(w)] == [i * 30 for i in range(30) if i * 30 + 20 > 600]


@pytest.mark.parametrize('absorb', [False, True])
def test_switch_off_keeps_late_speech_its_own(absorb):
    existing, recordings = published()
    kept = planner.preserve_finished_windows(plan(), existing, recordings, absorb_late=absorb)
    [card], fresh = split(kept)
    early = [s for w in fresh for s in starts(w) if s < 300]
    assert bool(early) is not absorb
    assert bool(card.get('_absorbed_late')) is absorb


@pytest.mark.parametrize('gone', ['deleted', 'discarded'])
def test_nothing_joins_a_deleted_or_discarded_card(gone):
    existing, recordings = published(**{gone: True})
    kept = planner.preserve_finished_windows(plan(), existing, recordings, absorb_late=True)
    retained, fresh = split(kept)
    assert not any(w.get('_absorbed_late') for w in retained)
    # The late turns before it stay valid speech of their own instead of vanishing with the tombstone.
    assert [s for w in fresh for s in starts(w) if s < 300] == [i * 30 for i in range(10)]


def test_nothing_joins_a_card_that_is_still_open():
    # Two open preview cards the outline now joins are both held provisionally (protect_provisional); their
    # extent belongs to ordinary planning and the size check, never to absorption.
    existing, recordings = published(v3_unlocked=True, status='in_progress')
    later = {
        **existing['p'],
        'id': 'q',
        'started_at': NOW + timedelta(seconds=600),
        'finished_at': NOW + timedelta(seconds=890),
    }
    existing['q'] = later
    recordings['r']['claims'].append(
        {'conversation_id': 'q', 'start': later['started_at'], 'end': later['finished_at']}
    )
    kept = planner.preserve_finished_windows(plan(), existing, recordings, protect_provisional=True, absorb_late=True)
    assert {w.get('existing_id') for w in kept} >= {'p', 'q'}
    assert not any(w.get('_absorbed_late') for w in kept)


@pytest.mark.parametrize('rewrites', [1, 2])
def test_a_later_burst_joins_a_card_whose_late_rewrite_is_spent(rewrites):
    # Sync lands in bursts: the first burst spent the card's late rewrite, the next one still joins it line to line.
    existing, recordings = published(v3_rewrites=rewrites)
    kept = planner.preserve_finished_windows(
        plan(), existing, recordings, absorb_late=True, now=NOW + timedelta(hours=2)
    )
    [card], fresh = split(kept)
    assert card.get('_absorbed_late')
    assert [s for w in fresh for s in starts(w) if s < 300] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'counter, threshold, count',
    [
        pytest.param({}, 48, 1, id='missing'),
        pytest.param({'v3_rewrites': None}, 48, 1, id='null'),
        pytest.param({'v3_rewrites': 0}, 48, 1, id='zero'),
        pytest.param({'v3_rewrites': 1}, 120, 2, id='one'),
    ],
)
@pytest.mark.parametrize('reaches_threshold', [False, True], ids=['below-threshold', 'at-threshold'])
async def test_late_speech_rewrite_is_counted_on_the_projected_card(
    monkeypatch, counter, threshold, count, reaches_threshold
):
    monkeypatch.setenv('CONVERSATIONS_V3_ABSORB_LATE_SPEECH', 'on')
    covered_words = 480
    covered = {'id': 'covered', 'text': 'covered ' * covered_words, 'start': 0, 'end': 20, 'is_user': True}
    coverage = NOW + timedelta(seconds=600)
    existing, recordings = published(transcript_segments=[covered], summary_covers_through=coverage, **counter)
    new_words = threshold if reaches_threshold else threshold - 1
    recordings['r'].update(
        id='r',
        started_at=NOW,
        source='omi',
        recording=True,
        transcript_segments=[
            {'id': 'late', 'text': 'late ' * new_words, 'start': 270, 'end': 290, 'is_user': True},
            {**covered, 'start': 300, 'end': 320},
        ],
    )
    now = NOW + timedelta(hours=4)
    groups = outline.stretches(recordings.values(), now)
    entry = {'first_line': 1, 'title': 'One talk', 'line': 'You talked.', 'kind': 'conversation', 'emoji': '💬'}
    monkeypatch.setattr(visibility, 'hydrate_recognition', lambda *_args: None)
    [row] = await service._plan_projection(  # pyright: ignore[reportPrivateUsage]
        'u',
        groups,
        [[{**entry, 'people': [], 'sections': []}]],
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
        silence_gap=outline.SILENCE,
        owner_cuts=None,
        now=now,
        lock_delay=timedelta(minutes=5),
        run_id=None,
        first_open_gating=False,
    )

    assert row['id'] == 'p'
    assert [segment['id'] for segment in row['transcript_segments']] == ['late', 'covered']
    if reaches_threshold:
        assert row['summary_covers_through'] is None
        assert row['v3_process_pending'] is True
        assert type(row['v3_rewrites']) is int
        assert row['v3_rewrites'] == count
        assert row[late_absorb.REWRITE_BASE_FIELD] == covered_words + new_words
    else:
        assert row['summary_covers_through'] == coverage
        assert not row.get('v3_process_pending')
        assert row.get('v3_rewrites') == counter.get('v3_rewrites')


def test_nothing_joins_a_card_published_more_than_a_day_ago():
    existing, recordings = published(v3_rewrites=1)
    kept = planner.preserve_finished_windows(
        plan(), existing, recordings, absorb_late=True, now=NOW + timedelta(days=2)
    )
    assert not any(w.get('_absorbed_late') for w in kept)


def absorbing(owner, now, *, burst=False):
    # The planner's rule without the clock (``planner._absorbing``): a spent card takes only a line-timed burst.
    return burst or owner.get('v3_rewrites', 0) == 0


def test_a_spent_card_takes_late_speech_only_line_to_line():
    # Without line times the reach is unknown: only a card whose first late rewrite is unspent takes late speech.
    spent = {'id': 'p', 'status': 'completed', 'finished_at': NOW, 'v3_rewrites': 1}
    assert late_absorb.absorb_unowned([None, None, spent], None, None, None, absorbing=absorbing) == [None, None, spent]
    fresh = {**spent, 'v3_rewrites': 0}
    assert late_absorb.absorb_unowned([None, None, fresh], None, None, None, absorbing=absorbing) == [fresh] * 3


def test_late_speech_inside_the_card_span_joins_across_a_long_pause():
    owner = {'id': 'p', 'status': 'completed', 'started_at': NOW, 'finished_at': NOW + timedelta(seconds=3000)}

    def at(start, end):
        return {'start': NOW + timedelta(seconds=start), 'end': NOW + timedelta(seconds=end)}

    # 20 minutes from the late line to the card's next line, but inside the card's own published span.
    lines = [at(1000, 1100), at(2300, 2400)]
    assert late_absorb.absorb_unowned([None, owner], None, lines, None, absorbing=absorbing) == [owner, owner]
    # The same pause before the card's span is a barrier (the 30-minute bridge stays impossible).
    early = {**owner, 'started_at': NOW + timedelta(seconds=2300)}
    assert late_absorb.absorb_unowned([None, early], None, lines, None, absorbing=absorbing) == [None, early]


def test_late_speech_joins_only_across_short_pauses():
    # Owner-account shape 2026-12-03: a late piece (0..60 s) and a published card (1500..1800 s) share one
    # stretch because nothing between them was loaded. 24 minutes of pause is not one talk: the piece stays its
    # own card and the published card keeps its minutes.
    turns = [(i * 15, i * 15 + 10) for i in range(4)] + [(1500 + i * 30, 1520 + i * 30) for i in range(10)]
    row = {
        'id': 'r',
        'started_at': NOW,
        'source': 'omi',
        'recording': True,
        'transcript_segments': [
            {'id': f't{i}', 'text': f'turn {i}', 'start': a, 'end': b, 'is_user': True}
            for i, (a, b) in enumerate(turns)
        ],
    }
    groups = outline.stretches([row], NOW + timedelta(hours=4), silence_gap=timedelta(minutes=30))
    entry = {'first_line': 1, 'title': 'One talk', 'line': 'You talked.', 'kind': 'conversation', 'emoji': '💬'}
    windows = planner.windows(groups, [[{**entry, 'people': [], 'sections': []}]])
    assert len(windows) == 1  # one planned window across the pause
    card = {
        'id': 'p',
        'status': 'completed',
        'v3_derived': True,
        'v3_recording_ids': ['r'],
        'started_at': NOW + timedelta(seconds=1500),
        'finished_at': NOW + timedelta(seconds=1800),
        'transcript_segments': [],
        'structured': {'title': 'Published'},
    }
    recordings = {'r': {'claims': [{'conversation_id': 'p', 'start': card['started_at'], 'end': card['finished_at']}]}}
    kept = planner.preserve_finished_windows(windows, {'p': card}, recordings, absorb_late=True)
    [published_card], fresh = split(kept)
    assert not published_card.get('_absorbed_late')
    assert min(starts(published_card)) == 1500
    assert [s for w in fresh for s in starts(w)] == [0, 15, 30, 45]


def test_absorb_reach_chains_through_short_pauses():
    owner = {'id': 'p', 'status': 'completed', 'finished_at': NOW}

    def at(start, end):
        return {'start': NOW + timedelta(seconds=start), 'end': NOW + timedelta(seconds=end)}

    # Pauses of 50 s: the whole late run reaches the card although it began half an hour before it.
    lines = [at(i * 200, i * 200 + 150) for i in range(10)] + [at(2000, 2100)]
    assert all(f is owner for f in planner._absorb_unowned([None] * 10 + [owner], None, lines))
    # A pause past the reach (450 s after 750 s) ends the run there: only the speech after it joins.
    lines = [at(0, 150), at(200, 350), at(400, 550), at(600, 750)] + [
        at(1200 + i * 200, 1350 + i * 200) for i in range(4)
    ]
    lines.append(at(2000, 2100))
    filled = planner._absorb_unowned([None] * 8 + [owner], None, lines)
    assert [f is owner for f in filled] == [False] * 4 + [True] * 5
