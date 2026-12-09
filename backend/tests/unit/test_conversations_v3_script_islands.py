"""Unpunctuated script loops collapse and sparse script islands leave a Latin-script card (``v3/pre_filter``).

Synthetic segments only; no model calls or customer fixtures.
"""

import pytest

from utils.conversations.v3 import pre_filter, quality_guards

ENGLISH = [
    'So the plan for tomorrow is to leave early and grab breakfast on the way',
    'That works for me as long as we are back before the afternoon meeting starts',
    'I will text everyone tonight so nobody forgets to bring their laptop charger',
]


def segment(text, start, end, **extra):
    return {
        'text': text,
        'start': start,
        'end': end,
        'is_user': False,
        'speaker': 'SPEAKER_01',
        'speaker_identity_status': 'not_user',
        **extra,
    }


def english_card(island, *, at=20.0):
    return [segment(ENGLISH[0], 0.0, 6.0), segment(ENGLISH[1], 6.0, 12.0), island, segment(ENGLISH[2], 40.0, 46.0)]


@pytest.mark.parametrize(
    'text,expected,removed',
    [
        ('字幕由社群提供字幕由社群提供字幕由社群提供字幕由社群提供', '字幕由社群提供', 3),
        (
            'ご視聴ありがとうございました ご視聴ありがとうございました ご視聴ありがとうございました',
            'ご視聴ありがとうございました',
            2,
        ),
        ('他说我们走吧我们走吧我们走吧', '他说我们走吧', 2),
        ('ありがとうございます、ありがとうございます、ありがとうございます、', 'ありがとうございます、', 2),
    ],
)
def test_unpunctuated_script_loop_keeps_one_copy(text, expected, removed):
    assert pre_filter.collapse_text(text) == (expected, removed)


@pytest.mark.parametrize(
    'text',
    [
        '哈哈哈哈哈哈哈哈哈',  # one character laughed nine times: not a phrase of three
        '对对对 对对对',  # two copies only
        '今天天气很好我们去公园散步吧',  # ordinary unpunctuated speech
        'na na na na na na na na na',  # Latin script: the clause rule owns it
    ],
)
def test_text_that_is_not_a_script_loop_is_unchanged(text):
    assert pre_filter.collapse_script_loop(text) == (text, 0)


def test_loop_with_closing_punctuation_collapses():
    assert pre_filter.collapse_text('我们走吧我们走吧我们走吧。') == ('我们走吧。', 2)


def test_copies_separated_by_punctuation_are_the_clause_rules():
    assert pre_filter.collapse_script_loop('谢谢。谢谢。谢谢。') == ('谢谢。谢谢。谢谢。', 0)
    assert pre_filter.collapse_text('对不起。对不起。对不起。') == ('对不起。', 2)


def test_owner_loop_is_never_collapsed():
    loop = segment('字幕由社群提供字幕由社群提供字幕由社群提供', 0.0, 20.0, is_user=True)
    assert pre_filter.collapse_segments([loop]) == ([loop], 0)


def test_sparse_script_island_leaves_an_english_card():
    island = segment('字幕由社群提供', 20.0, 39.0)  # 7 characters over 19 s
    kept, removed = pre_filter.collapse_segments(english_card(island), language='en')
    assert island not in kept and removed == 1
    assert [s['text'] for s in kept] == ENGLISH


def test_bilingual_speech_at_a_normal_rate_stays():
    spoken = segment('我们明天早上八点在公司门口集合然后一起去机场接客户', 20.0, 26.0)  # ~4 characters a second
    kept, removed = pre_filter.collapse_segments(english_card(spoken), language='en')
    assert spoken in kept and removed == 0


@pytest.mark.parametrize('language', ['zh', 'zh-CN', 'ja', 'ko', 'th'])
def test_card_in_an_unspaced_script_language_keeps_its_sparse_segments(language):
    island = segment('字幕由社群提供', 20.0, 39.0)
    assert island in pre_filter.collapse_segments(english_card(island), language=language)[0]


@pytest.mark.parametrize(
    'extra', [{'is_user': True}, {'speaker_identity_status': 'user'}, {'speaker_label_source': 'manual'}]
)
def test_owner_and_manually_labelled_islands_stay(extra):
    island = segment('字幕由社群提供', 20.0, 39.0, **extra)
    assert island in pre_filter.collapse_segments(english_card(island), language='en')[0]


def test_mandarin_card_keeps_its_slow_segments():
    # The 2026-11-28 shape: a script-dominant card whose slow segments are real speech.
    card = [
        segment('我们今天先把这个季度的预算过一遍然后再讨论招聘计划', 0.0, 6.0),
        segment('嗯好的', 6.0, 9.0),  # 1 character a second
        segment('那个市场部的数字我昨天已经发给你了你看一下有没有问题', 9.0, 15.0),
        segment('OK', 15.0, 16.0),
    ]
    assert pre_filter.collapse_segments(card, language='multi') == (card, 0)


def test_bilingual_english_card_keeps_a_short_slow_script_reply():
    # The 2026-11-28 shape: an English-led card where about a sixth of the other speech is real Mandarin.
    reply = segment('好的', 20.0, 26.0)  # 2 characters over 6 s
    card = english_card(reply) + [segment('我们下午三点在会议室见面然后再讨论这个预算问题吧', 50.0, 56.0)]
    assert reply in pre_filter.collapse_segments(card, language='en')[0]


def test_mixed_script_segment_under_the_script_share_stays():
    mixed = segment('the meeting 字幕 notes are shared', 20.0, 39.0)
    assert mixed in pre_filter.collapse_segments(english_card(mixed), language='en')[0]


def test_segment_without_clock_stays():
    island = segment('字幕由社群提供', None, None)
    assert island in pre_filter.collapse_segments(english_card(island), language='en')[0]


@pytest.mark.parametrize('status', [None, 'unknown', 'ambiguous', 'no_match'])
def test_unresolved_island_stays_without_conclusive_owner_comparison(status):
    # #27687: unresolved or unenrolled speech may be the wearer and is never dropped.
    island = segment('字幕由社群提供', 20.0, 39.0, speaker_identity_status=status)
    kept, removed = pre_filter.collapse_segments(english_card(island), language='en', owner_compared=False)
    assert island in kept and removed == 0


def test_no_match_island_leaves_only_when_owner_profile_was_compared():
    island = segment('字幕由社群提供', 20.0, 39.0, speaker_identity_status='no_match')
    resolved = {'status': 'resolved', 'owner_profile_compared': True}
    unresolved = {'status': 'partial_budget', 'owner_profile_compared': True}
    kept_uncompared, removed_uncompared = quality_guards.project_segments(
        english_card(island), language='en', resolution=unresolved
    )
    assert island in kept_uncompared and removed_uncompared == 0
    kept_compared, removed_compared = quality_guards.project_segments(
        english_card(island), language='en', resolution=resolved
    )
    assert island not in kept_compared and removed_compared == 1
