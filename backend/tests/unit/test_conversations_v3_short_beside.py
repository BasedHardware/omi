"""A listed short conversation beside a listed full one stays hidden (visibility.hide_short_beside).

Synthetic rows; no model calls or customer fixtures. The pass-level path is the pipeline-lab scenario
home_short_beside_conversation.
"""

from datetime import datetime, timedelta, timezone

from typing import Any

from utils.conversations.v3 import visibility

T0 = datetime(2026, 12, 3, 14, tzinfo=timezone.utc)


def card(cid, start, end, reason='conversation', hidden=False, **extra):
    return {
        'id': cid,
        'v3_derived': True,
        'started_at': T0 + timedelta(seconds=start),
        'finished_at': T0 + timedelta(seconds=end),
        'home_hidden': hidden,
        'home_hidden_reason': reason,
        **extra,
    }


def short(cid, start, end, **extra):
    return card(cid, start, end, reason='below_word_minimum', **extra)


def test_short_within_reach_of_a_loaded_full_card_is_hidden_and_keeps_its_reason():
    rows = [short('s', 900, 930)]
    hidden = visibility.hide_short_beside(rows, {'full': card('full', 0, 700)})  # 200 s apart
    assert hidden == ['s']
    assert rows[0]['home_hidden'] is True and rows[0]['home_hidden_reason'] == 'below_word_minimum'


def test_short_with_nothing_full_beside_it_stays_listed():
    rows = [short('s', 2000, 2030), short('t', 2100, 2120)]  # two shorts, no full card within reach
    assert visibility.hide_short_beside(rows, {'full': card('full', 0, 1600)}) == []  # 400 s apart
    assert [r['home_hidden'] for r in rows] == [False, False]


def test_full_card_planned_in_the_same_pass_counts():
    rows = [card('full', 0, 600), short('s', 650, 680)]
    assert visibility.hide_short_beside(rows, {}) == ['s']


def test_only_listed_full_cards_count():
    for neighbour in (
        card('n', 0, 600, hidden=True, reason='media'),
        card('n', 0, 600, deleted=True),
        card('n', 0, 600, discarded=True),
        short('n', 0, 600),
        card('n', 0, 600, reason='uncertain_background_below_word_minimum'),
        card('n', 0, 600, dream_duplicate_of='other'),
        card('n', 0, 600, status='failed'),
        card('n', 0, 600, recording=True),
    ):
        rows = [short('s', 650, 680)]
        assert visibility.hide_short_beside(rows, {'n': neighbour}) == []


def test_a_planned_row_replaces_its_stored_copy():
    # The stored copy was full; this pass replans it short: it no longer shields anything.
    rows = [short('n', 0, 60), short('s', 100, 130)]
    assert visibility.hide_short_beside(rows, {'n': card('n', 0, 600)}) == []


def test_manual_end_and_already_hidden_rows_are_untouched():
    rows = [short('m', 650, 680, manual_end=True), short('h', 650, 680, hidden=True)]
    assert visibility.hide_short_beside(rows, {'full': card('full', 0, 600)}) == []
    assert rows[0]['home_hidden'] is False and rows[1]['home_hidden'] is True


def test_short_inside_a_full_cards_minutes_is_hidden():
    rows = [card('u', 100, 130, reason='uncertain_background_below_word_minimum')]
    assert visibility.hide_short_beside(rows, {'full': card('full', 0, 3600)}) == ['u']


def test_tiny_uncertain_background_hides_only_when_finished_and_automatic(monkeypatch):
    args: dict[str, Any] = dict(words=400, own_words=19, finished=True, manual_end=False, list_short=True)
    row = {'r': {'transcript_segments': []}}

    def hidden(**changes):
        return visibility.project('background', row, ['r'], **{**args, **changes})[1]

    assert hidden()
    assert not hidden(own_words=20)
    assert not hidden(manual_end=True)
    assert not hidden(finished=False)
    assert not hidden(uncertain_background_min_words=0)
    assert not visibility.project('conversation', row, ['r'], **args)[1]
    monkeypatch.setenv('CONVERSATIONS_V3_HOME_FRAGMENT_FILTER', 'off')
    assert not hidden()
