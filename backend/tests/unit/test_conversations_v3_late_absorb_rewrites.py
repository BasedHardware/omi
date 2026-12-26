"""Notes rewrites of a published card that takes late speech in several bursts (``v3/late_absorb``)."""

from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations.v3 import late_absorb

END = datetime(2026, 12, 6, 3, tzinfo=timezone.utc)


def fires(prior, previous_words, unseen_words, *, now=END + timedelta(hours=1)):
    return late_absorb.late_rewrite(**late_absorb.rewrite_inputs(prior, previous_words, unseen_words), now=now)


def test_first_late_rewrite_keeps_its_rule():
    assert fires({'finished_at': END}, 400, 40)  # 10% of the card
    assert not fires({'finished_at': END}, 2000, 99)
    assert fires({'finished_at': END}, 2000, 100)
    assert not fires({'finished_at': END}, 2000, 100, now=END + timedelta(days=2))


@pytest.mark.parametrize(
    'card,base,unseen,expected',
    [
        (1000, 1000, 99, False),  # under the 100-word floor
        (1000, 1000, 250, True),  # 25% of 1000
        (1000, 1000, 249, False),
        (2000, 1800, 299, False),  # 200 earlier burst words plus 299 now: 499 of the 500 needed
        (2000, 1700, 200, True),  # 300 earlier burst words plus 200 now reach 500
        (300, 300, 100, True),  # small card: the 100-word floor
    ],
)
def test_second_rewrite_needs_words_since_the_first(card, base, unseen, expected):
    prior = {'finished_at': END, 'v3_rewrites': 1, late_absorb.REWRITE_BASE_FIELD: base}
    assert fires(prior, card, unseen) is expected


def test_second_rewrite_without_a_base_counts_this_landing_only():
    prior = {'finished_at': END, 'v3_rewrites': 1}
    assert not fires(prior, 2000, 499)
    assert fires(prior, 2000, 500)


def test_never_a_third_rewrite():
    prior = {'finished_at': END, 'v3_rewrites': 2, late_absorb.REWRITE_BASE_FIELD: 0}
    assert not fires(prior, 1000, 5000)


def test_a_burst_without_new_words_never_rewrites():
    prior = {'finished_at': END, 'v3_rewrites': 1, late_absorb.REWRITE_BASE_FIELD: 0}
    assert not fires(prior, 1000, 0)


def test_count_rewrite_moves_the_base_only_on_a_counted_rewrite():
    row = {}
    late_absorb.count_rewrite(row, {'v3_rewrites': 1, late_absorb.REWRITE_BASE_FIELD: 900}, counted=False, words=1200)
    assert row == {'v3_rewrites': 1}
    late_absorb.count_rewrite(row, {'v3_rewrites': 1}, counted=True, words=1200)
    assert row == {'v3_rewrites': 2, late_absorb.REWRITE_BASE_FIELD: 1200}
    fresh = {}
    late_absorb.count_rewrite(fresh, None, counted=False, words=10)
    assert fresh == {'v3_rewrites': 0}
