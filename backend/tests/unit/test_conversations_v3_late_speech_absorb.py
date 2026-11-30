"""Late speech joins the published card the outline planned it with (CONVERSATIONS_V3_ABSORB_LATE_SPEECH).

Synthetic recorded-clock contracts; no model calls or customer fixtures. The service-level path (claims,
bounds, segment offsets across passes) is in test_conversations_v3_claim_growth.
"""

from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations.v3 import outline, planner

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


def test_late_speech_before_a_published_card_joins_it_and_the_live_tail_stays_open():
    existing, recordings = published()
    kept = planner.preserve_finished_windows(plan(), existing, recordings, absorb_late=True)
    [card], fresh = split(kept)
    assert starts(card) == [i * 30 for i in range(20) if i * 30 + 20 <= 600]
    assert card.get('_absorbed_late') and card['existing_id'] == 'p'
    # Speech after the card's last published turn is the live continuation, never pulled into it.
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


@pytest.mark.parametrize('spent', ['rewritten', 'stale'])
def test_nothing_joins_a_card_whose_late_rewrite_is_spent(spent):
    # Absorbed speech must reach the card's notes: without its one late rewrite (planner.late_rewrite) the
    # late speech keeps its own card, as with absorption off.
    existing, recordings = published(**({'v3_rewrites': 1} if spent == 'rewritten' else {}))
    now = NOW + (timedelta(hours=2) if spent == 'rewritten' else timedelta(days=2))
    kept = planner.preserve_finished_windows(plan(), existing, recordings, absorb_late=True, now=now)
    assert not any(w.get('_absorbed_late') for w in kept)
    fresh = planner.preserve_finished_windows(plan(), *published(), absorb_late=True, now=NOW + timedelta(hours=2))
    assert any(w.get('_absorbed_late') for w in fresh)
