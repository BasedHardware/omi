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


def worded(cid, start, end, words, **extra):
    return short(cid, start, end, transcript_segments=[{'text': ' '.join(['word'] * words)}], **extra)


def test_a_chain_of_shorts_lists_only_its_wordiest_member():
    # a-b 60 s apart, b-c 240 s apart: one chain through b. d stands 600 s past c: alone.
    rows = [worded('a', 0, 30, 40), worded('b', 90, 120, 90), worded('c', 360, 400, 60), worded('d', 1000, 1030, 10)]
    assert visibility.hide_short_chains(rows) == ['a', 'c']
    assert [r['home_hidden'] for r in rows] == [True, False, True, False]
    assert all(r['home_hidden_reason'] == 'below_word_minimum' for r in rows)


def test_a_chain_keeps_every_member_carrying_action_items():
    rows = [
        worded('a', 0, 30, 10, structured={'action_items': [{'description': 'call back'}]}),
        worded('b', 60, 90, 90),
        worded('c', 120, 150, 5, action_items_count=1),
    ]
    assert visibility.hide_short_chains(rows) == ['b']
    assert [r['home_hidden'] for r in rows] == [False, True, False]


def test_chains_never_touch_manual_end_hidden_full_or_stored_rows():
    rows = [
        worded('m', 0, 30, 5, manual_end=True),
        worded('h', 40, 60, 5, hidden=True),
        card('f', 80, 100),
        worded('s', 120, 150, 50),
    ]
    assert visibility.hide_short_chains(rows) == []
    assert [r['home_hidden'] for r in rows] == [False, True, False, False]


def test_standalone_shorts_stay_listed():
    rows = [worded('a', 0, 30, 10), worded('b', 400, 430, 10)]  # 370 s apart
    assert visibility.hide_short_chains(rows) == []


def test_pass_hides_chains_only_under_the_fragment_filter(monkeypatch):
    monkeypatch.setattr(visibility, 'home_lists_short', lambda: True)
    rows = [worded('a', 0, 30, 10), worded('b', 60, 90, 20)]
    monkeypatch.setenv('CONVERSATIONS_V3_HOME_FRAGMENT_FILTER', 'off')
    visibility.with_short_beside_hidden(rows, {})
    assert [r['home_hidden'] for r in rows] == [False, False]
    monkeypatch.delenv('CONVERSATIONS_V3_HOME_FRAGMENT_FILTER')
    visibility.with_short_beside_hidden(rows, {})
    assert [r['home_hidden'] for r in rows] == [True, False]
