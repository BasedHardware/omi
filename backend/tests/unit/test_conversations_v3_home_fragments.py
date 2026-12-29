"""Phantom script cards whatever the outline called them, and the 20-word floor for every listed short card.

``admission.home_hide_reason`` (sparse script placeholder with no owner speech) and ``visibility.hide_fragments``.
Synthetic rows only; no model calls or customer fixtures.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from utils.conversations import admission
from utils.conversations.v3 import visibility

T0 = datetime(2026, 12, 7, 14, tzinfo=timezone.utc)


def sparse_segments(**extra):
    # The 12-07 phantom shape: a few short script utterances over ~2 minutes, well under 0.75 script-words a second.
    return [
        {'text': 'うん、そう', 'start': 0.0, 'end': 6.0, 'is_user': False, **extra},
        {'text': 'ちょっと待って', 'start': 40.0, 'end': 48.0, 'is_user': False},
        {'text': 'はい', 'start': 90.0, 'end': 94.0, 'is_user': False},
        {'text': 'ありがとう', 'start': 120.0, 'end': 126.0, 'is_user': False},
    ]


def hide(segments, *, title='Quick check-in about dinner plans', words=33, seconds=127.0, manual=False):
    return admission.home_hide_reason(title=title, words=words, seconds=seconds, manual_end=manual, segments=segments)


def test_sparse_script_phantom_is_hidden_whatever_its_title():
    assert hide(sparse_segments()) == admission.FRAGMENT_TITLE_REASON


@pytest.mark.parametrize(
    'extra', [{'is_user': True}, {'speaker_identity_status': 'user'}, {'speaker_label_source': 'manual'}]
)
def test_owner_speech_keeps_the_card(extra):
    assert hide(sparse_segments(**extra)) is None


def test_manual_end_keeps_the_card():
    assert hide(sparse_segments(), manual=True) is None


def test_sixty_script_words_keep_the_card_without_a_placeholder_title():
    assert hide(sparse_segments(), words=60) is None


def test_dense_script_speech_keeps_the_card():
    dense = [{'text': '我们今天讨论一下产品发布的进度安排', 'start': 0.0, 'end': 50.0, 'is_user': False}]
    assert hide(dense, words=59, seconds=60.0) is None


def test_quality_guards_off_restores(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_QUALITY_GUARDS', 'off')
    assert hide(sparse_segments()) is None


def row(cid, start, end, *, words=10, reason='below_word_minimum', hidden=False, title='Dinner plans', **extra) -> Any:
    return {
        'id': cid,
        'v3_derived': True,
        'started_at': T0 + timedelta(seconds=start),
        'finished_at': T0 + timedelta(seconds=end),
        'home_hidden': hidden,
        'home_hidden_reason': reason,
        'structured': {'title': title},
        'transcript_segments': [{'text': ' '.join(['word'] * words), 'start': 0.0, 'end': 5.0, 'is_user': False}],
        **extra,
    }


def test_listed_short_under_twenty_words_is_hidden_and_keeps_its_reason():
    rows = [row('s', 0, 60, words=12)]
    assert visibility.hide_fragments(rows, {}) == ['s']
    assert rows[0]['home_hidden'] is True and rows[0]['home_hidden_reason'] == 'below_word_minimum'


def test_listed_short_of_twenty_words_stays():
    rows = [row('s', 0, 60, words=20)]
    assert visibility.hide_fragments(rows, {}) == [] and rows[0]['home_hidden'] is False


@pytest.mark.parametrize(
    'extra',
    [
        {'manual_end': True},
        {'structured': {'title': 'Dinner plans', 'action_items': [{'description': 'Book a table'}]}},
        {'action_items_count': 1},
    ],
)
def test_manual_end_and_action_items_stay_listed(extra):
    rows = [row('s', 0, 60, words=7, **extra)]
    assert visibility.hide_fragments(rows, {}) == [] and rows[0]['home_hidden'] is False


def test_full_or_hidden_cards_are_untouched():
    rows = [
        row('full', 0, 60, words=7, reason='conversation'),
        row('media', 70, 90, words=7, hidden=True, reason='media'),
    ]
    assert visibility.hide_fragments(rows, {}) == []


def test_zero_owner_short_titled_like_a_media_card_beside_it_is_hidden():
    rows = [row('s', 0, 14, words=40, title='Anime Episode Dialogue'), row('m', 20, 900, words=500, hidden=True,
            reason='media', kind='media', title='anime episode dialogue.')]  # fmt: skip
    assert visibility.hide_fragments(rows, {}) == ['s']


def test_media_card_loaded_from_storage_counts():
    rows = [row('s', 0, 14, words=40, title='Anime Episode Dialogue')]
    existing = {'m': row('m', 200, 900, hidden=True, reason='media', kind='media', title='Anime Episode Dialogue')}
    assert visibility.hide_fragments(rows, existing) == ['s']


@pytest.mark.parametrize(
    'short,media',
    [
        ({'title': 'Anime Episode Dialogue', 'owner': True}, {'start': 20, 'title': 'Anime Episode Dialogue'}),
        ({'title': 'Anime Episode Dialogue', 'owner': False}, {'start': 400, 'title': 'Anime Episode Dialogue'}),
        ({'title': 'Planning the trip', 'owner': False}, {'start': 20, 'title': 'Anime Episode Dialogue'}),
    ],
)
def test_title_rule_needs_zero_owner_same_title_and_reach(short, media):
    rows = [row('s', 0, 14, words=40, title=short['title'])]
    rows[0]['transcript_segments'][0]['is_user'] = short['owner']
    rows.append(row('m', media['start'], 900, hidden=True, reason='media', kind='media', title=media['title']))
    assert visibility.hide_fragments(rows, {}) == []


def test_pass_applies_only_with_short_listing_and_the_fragment_filter(monkeypatch):
    monkeypatch.setattr(visibility, 'home_lists_short', lambda: True)
    rows = [row('s', 0, 60, words=7)]
    visibility.with_short_beside_hidden(rows, {})
    assert rows[0]['home_hidden'] is True
    monkeypatch.setenv(visibility.HOME_FRAGMENT_FILTER_ENV, 'off')
    rows = [row('s', 0, 60, words=7)]
    visibility.with_short_beside_hidden(rows, {})
    assert rows[0]['home_hidden'] is False


@pytest.mark.parametrize(
    'extra',
    [{'starred': True}, {'user_title': 'My note'}, {'has_photos': True}, {'sync_relevance_user_kept': True}],
)
def test_user_curated_short_cards_are_never_hidden_by_fragments_or_chains(extra):
    curated = row('curated', 0, 60, words=7, **extra)
    neighbour = row('other', 120, 180, words=40)
    assert visibility.hide_fragments([curated], {}) == []
    assert curated['home_hidden'] is False
    assert visibility.hide_short_chains([curated, neighbour]) == []
    assert curated['home_hidden'] is False and neighbour['home_hidden'] is False
