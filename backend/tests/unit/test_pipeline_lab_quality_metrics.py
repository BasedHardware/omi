"""Home leak metrics use the effective classification after planner promotion."""

import pytest

from testing.pipeline_lab.quality_metrics import card_facts, summarize


@pytest.mark.parametrize('outline_kind', ['media', 'background'])
def test_promoted_passive_outline_is_counted_separately(outline_kind):
    def card(shown, **v3):
        return card_facts({'v3': v3}, shown=shown, memories=0, actions=0)

    cards = [
        card(True, kind='conversation', outline_kind=outline_kind, home_hidden_reason='wearer_recognition_uncertain'),
        card(False, kind='conversation', outline_kind=outline_kind),
        card(True, kind=outline_kind),
        card(True, kind='conversation', home_hidden_reason=outline_kind),
        card(False, kind=outline_kind),
    ]
    scores = summarize(cards)
    assert scores['uncertain_background_promoted_shown'] == 1
    assert scores['r20261026_02_media_or_bg_shown'] == 2
    assert scores['r20261026_02_total_leaks'] == 2


def _card(shown=True, *, title='Plain', segments=None, sections=(), **v3):
    row = {
        'structured': {'title': title, 'sections': list(sections)},
        'segments': [{'text': 'one two three', 'is_user': False}] if segments is None else segments,
        'v3': v3,
    }
    return card_facts(row, shown=shown, memories=0, actions=0)


def test_short_shown_cards_counts_listed_cards_under_a_word_minimum():
    cards = [
        _card(home_hidden_reason='below_word_minimum'),
        _card(home_hidden_reason='uncertain_background_below_word_minimum'),
        _card(home_hidden_reason='conversation'),
        _card(False, home_hidden_reason='below_word_minimum'),
    ]
    assert summarize(cards)['short_shown_cards'] == 2


@pytest.mark.parametrize(
    ('title', 'compound'),
    [('Budget and hiring', 1), ('Budget, hiring', 1), ('R&D sync', 1), ('Brand review', 0), ('Andrew catch-up', 0)],
)
def test_compound_title_shown_count(title, compound):
    assert summarize([_card(title=title), _card(False, title='A and B')])['compound_title_shown_count'] == compound


def test_language_named_title_counts_short_cards_anywhere_in_the_title():
    long_text = [{'text': ' '.join(['word'] * 60), 'is_user': False}]
    cards = [
        _card(title='Brief Japanese Speech'),
        _card(title='Mandarin Activity Discussion'),
        _card(title='Unclear Korean and lunch'),
        _card(title='Japanese lesson plan', segments=long_text),
        _card(title='Thailand trip'),
        _card(False, title='Brief Japanese Speech'),
    ]
    assert summarize(cards)['language_named_title_shown_count'] == 3


def test_sections_exceed_segments_shown():
    segment = [{'text': 'hello there', 'is_user': False}]
    cards = [
        _card(segments=segment, sections=[{'title': 'a'}, {'title': 'b'}]),
        _card(segments=segment, sections=[{'title': 'a'}]),
        _card(False, segments=segment, sections=[{'title': 'a'}, {'title': 'b'}]),
    ]
    assert summarize(cards)['sections_exceed_segments_shown'] == 1


def test_zero_owner_dense_label_shown():
    def segments(labels, owner=False):
        return [{'text': 'hi', 'speaker': f'SPEAKER_{i % labels}', 'is_user': owner and i == 0} for i in range(300)]

    cards = [
        _card(segments=segments(90)),  # 0.3 labels per segment
        _card(segments=segments(89)),
        _card(segments=segments(90, owner=True)),
        _card(segments=segments(90)[:299]),
        _card(False, segments=segments(90)),
    ]
    assert summarize(cards)['zero_owner_dense_label_shown'] == 1
