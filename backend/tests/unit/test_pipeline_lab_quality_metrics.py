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
