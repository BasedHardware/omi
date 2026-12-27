"""What a conversation says about lines that were deleted beside it, and what its reader makes of that."""

import logging

import pytest

from database.conversation_disclosure import CLEAN_OF, UNMARKED
from tests.unit.test_integration_deleted_pieces import SPEECH, _add, _at, _claim, _source
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from utils.conversations import media_disclosure

LINES = [dict(SPEECH[0], start=0, end=1), dict(SPEECH[2], start=2, end=3)]
NOTES = dict(title='from every line', overview='from every line', action_items=[dict(description='from every line')])


def _read(store, mark, *, owner=True, **fields):
    row = _add(store, 'card', speech=LINES, sources=['source'], **fields)
    _source(store, 'source', [_claim('card')])
    row.update(structured=NOTES, transcript_segments=LINES, transcript_segments_compressed=False)
    if mark is not None:
        row[UNMARKED] = mark
    return media_disclosure.project_card(UID, 'card', row, owner=owner)


def _ids(card):
    return [line['id'] for line in card['transcript_segments']]


def _mark(**fields):
    return [dict(conversation_id='gone', **fields)]


@pytest.mark.parametrize('owner', [True, False])
@pytest.mark.parametrize(
    'mark',
    [
        _mark(ids=['c']),
        _mark(start=_at(2), end=_at(3)),
        _mark(ids=['c'], start=_at(2), end=_at(3)),
        _mark(ids=['c'], start=_at(3)),
        [7, *_mark(ids=['c', 7, 'a/b'])],
    ],
)
def test_the_line_a_mark_names_is_left_out_with_the_notes(store, mark, owner):
    card = _read(store, mark, owner=owner)
    assert _ids(card) == ['a'] and 'every line' not in str(card)


@pytest.mark.parametrize('owner', [True, False])
@pytest.mark.parametrize(
    'mark',
    [None, [], _mark(ids=['gone-too']), 'x', 7, [7], [{}], _mark(ids='c'), _mark(ids=['a/c', '']), _mark(start=_at(2))]
    + [_mark(start=_at(3), end=_at(2)), _mark(start='x', end='y'), dict(ids=['c'])],
)
def test_a_mark_that_names_no_stored_line_hides_nothing(store, mark, owner, caplog):
    """The living words of the conversation stay, also when nobody can tell what a mark means. That is counted."""
    with caplog.at_level(logging.WARNING):
        card = _read(store, mark, owner=owner)
    assert _ids(card) == ['a', 'c'] and card['structured'] == NOTES
    readable = not mark or mark == _mark(ids=['gone-too'])
    assert ('from=mark to=shown' in caplog.text) == (not readable)
    assert 'gone' not in caplog.text and 'card' not in caplog.text


def test_a_mark_with_words_says_so_to_nobody(store):
    """The words are there for the builder. No reader returns them, nor the mark itself."""
    card = _read(store, _mark(ids=['c'], start=_at(2), end=_at(3), text='sealed'), **{CLEAN_OF: ['gone']})
    assert _ids(card) == ['a'] and not {UNMARKED, CLEAN_OF} & set(card) and 'sealed' not in str(card)
