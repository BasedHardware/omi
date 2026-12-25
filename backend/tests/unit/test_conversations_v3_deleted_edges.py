"""Words left at the edge of a deleted conversation (``outline`` masks a recording's ``deleted_spans``)."""

from copy import deepcopy
from datetime import timedelta

import pytest

from database import conversations_v3 as store
from utils.conversations.v3 import outline
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import (
    T0,
    decoded,
    disable_live_title_unless_test_opts_in,  # noqa: F401
    reconcile_at,
)
from tests.unit.test_conversations_v3_settle_older import cards, put, synced

READY = T0 + timedelta(minutes=20)
LATER = READY + timedelta(hours=1)
SHAPES = {
    'first word without a length': lambda s: s.insert(0, {**s[0], 'id': 'p', 'text': 'Well', 'end': 0.0}),
    'first word without an end': lambda s: s.insert(0, {**s[0], 'id': 'p', 'text': 'Well', 'end': None}),
    'last word without a length': lambda s: s.append({**s[-1], 'id': 'p', 'text': 'bye', 'start': s[-1]['end']}),
    'plain': lambda s: None,
}


def delete(strict, card):  # noqa: F811
    """What the person's delete leaves: the marker, the released claims and no card."""
    strict.rows[('users', 'synthetic', 'deleted_conversations', card['id'])] = {'conversation_id': card['id']}
    store.release_claims('synthetic', card, firestore_client=strict)
    del strict.rows[path(card['id'])]


@pytest.mark.asyncio
@pytest.mark.parametrize('shape', SHAPES)
@pytest.mark.parametrize('again', [True, False])
async def test_a_deleted_conversation_never_comes_back_or_blocks_the_rest(
    strict, monkeypatch, shape, again
):  # noqa: F811
    row = synced('a', T0, 1000, READY)
    SHAPES[shape](row['transcript_segments'])
    put(strict, row)
    assert await reconcile_at(strict, monkeypatch, READY + timedelta(minutes=30)) == 'committed'
    (card,) = cards(strict, 'a')
    delete(strict, card)
    # Its recording is only a neighbour of the next one, or is owed again itself.
    strict.rows[path('a')].update(v3_pending=again, v3_pending_since=LATER)
    put(strict, synced('b', T0 + timedelta(hours=2), 1000, LATER))
    result = await reconcile_at(strict, monkeypatch, T0 + timedelta(hours=4))
    assert (result, len(cards(strict, 'a')), len(cards(strict, 'b'))) == ('committed', 0, 1)


@pytest.mark.asyncio
async def test_a_deleted_conversation_of_one_word_stays_deleted(strict, monkeypatch):  # noqa: F811
    row = synced('a', T0, 1000, READY)
    word = {**row['transcript_segments'][-1], 'id': 'p', 'text': 'bye', 'start': 4000.0, 'end': 4000.0}
    row['transcript_segments'].append(word)
    row['finished_at'] = T0 + timedelta(seconds=4000)
    put(strict, row)
    now = T0 + timedelta(hours=2)
    assert await reconcile_at(strict, monkeypatch, now) == 'committed'
    kept, alone = sorted(cards(strict, 'a'), key=lambda card: card['started_at'])
    delete(strict, alone)
    (span,) = strict.rows[path('a')]['deleted_spans']
    assert span['start'] == span['end']
    strict.rows[path('a')].update(v3_pending=True, v3_pending_since=now)
    put(strict, synced('b', T0 + timedelta(hours=3), 1000, now + timedelta(hours=1, minutes=20)))
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(hours=5)) == 'committed'
    assert [card['id'] for card in cards(strict, 'a')] == [kept['id']]
    assert len(cards(strict, 'b')) == 1


@pytest.mark.asyncio
async def test_a_kept_card_that_starts_where_the_deleted_one_ended_keeps_its_first_word(
    strict, monkeypatch
):  # noqa: F811
    row = synced('a', T0, 1000, READY)
    SHAPES['first word without a length'](row['transcript_segments'])
    put(strict, row)
    assert await reconcile_at(strict, monkeypatch, READY + timedelta(minutes=30)) == 'committed'
    (card,) = cards(strict, 'a')
    claims = deepcopy(strict.rows[path('a')]['claims'])
    lines = [line['id'] for line in decoded(card)]
    assert lines[0] == 'p'
    strict.rows[path('a')].update(
        deleted_spans=[{'conversation_id': 'gone', 'start': T0 - timedelta(minutes=5), 'end': T0}],
        v3_pending=True,
        v3_pending_since=LATER,
    )
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(hours=4)) == 'committed'
    (after,) = cards(strict, 'a')
    assert (after['id'], [line['id'] for line in decoded(after)]) == (card['id'], lines)
    assert strict.rows[path('a')]['claims'] == claims


S = timedelta(seconds=1)
TICK = timedelta(microseconds=1)
NEAR = timedelta(milliseconds=10)


@pytest.mark.parametrize(
    'start, end, deleted',
    [
        (0 * S, 0 * S, True),
        (10 * S, 10 * S, True),
        (-TICK, -TICK, True),  # the same word, its stored time rounded the other way
        (-9 * S, TICK, True),
        # What was said right before and right after stays.
        (-9 * S, 0 * S, False),
        (10 * S, 19 * S, False),
        (-NEAR, -NEAR, False),
        (10 * S + NEAR, 10 * S + NEAR, False),
    ],
)
def test_only_words_of_the_deleted_conversation_are_left_out(start, end, deleted):
    span = {'start': T0, 'end': T0 + 10 * S}
    assert outline._deleted(T0 + start, T0 + end, span) is deleted


@pytest.mark.parametrize('start, end, deleted', [(0 * S, 5 * S, True), (-5 * S, 0 * S, False), (S, 5 * S, False)])
def test_a_deleted_conversation_of_one_word_without_a_length(start, end, deleted):
    assert outline._deleted(T0 + start, T0 + end, {'start': T0, 'end': T0}) is deleted
