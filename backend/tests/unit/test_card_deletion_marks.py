"""What a conversation says about lines that were deleted beside it, and what its reader makes of that."""

import logging

import pytest

from database.conversation_disclosure import CLEAN_OF, CLEANED_AT, UNMARKED
from tests.unit.test_history_gate_surfaces import app_folder, app_list, text, world  # noqa: F401
from tests.unit.test_integration_deleted_pieces import SPEECH, _add, _at, _claim, _source
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from utils.conversations import media_disclosure

LINES = [dict(SPEECH[0], start=0, end=1), dict(SPEECH[2], start=2, end=3)]
NOTES = dict(title='from every line', overview='from every line', action_items=[dict(description='from every line')])


def _stored(store, mark, *, lines=LINES, **fields):
    row = _add(store, 'card', speech=LINES, sources=['source'], **fields)
    _source(store, 'source', [_claim('card')])
    row.update(structured=NOTES, transcript_segments=lines, transcript_segments_compressed=False)
    if mark is not None:
        row[UNMARKED] = mark
    return row


def _read(store, mark, *, owner=True, **fields):
    return media_disclosure.project_card(UID, 'card', _stored(store, mark, **fields), owner=owner)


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


@pytest.mark.parametrize('owner', [True, False])
def test_a_page_of_cards_leaves_the_named_line_out_too(store, owner):
    row = _stored(store, _mark(ids=['c']), external_data={}, sync_merged_from=[])
    (card,) = media_disclosure.visible_cards(UID, [row], owner=owner)
    assert _ids(card) == ['a'] and 'every line' not in str(card)


@pytest.mark.parametrize('mark, held', [(None, False), (_mark(ids=['gone-too']), False), (_mark(ids=['c']), True)])
def test_nothing_is_made_from_a_card_that_stores_a_named_line(store, mark, held):
    assert media_disclosure.read_card(UID, 'card', _stored(store, mark), owner=True).holds_deleted is held


@pytest.mark.parametrize('mark, shown', [(None, True), (_mark(ids=['c']), False), (_mark(ids=['gone-too']), False)])
def test_a_card_whose_lines_were_not_read_can_hold_the_named_one(store, mark, shown):
    row = _stored(store, mark, lines=None, external_data={}, sync_merged_from=[])
    assert ('every line' in str(media_disclosure.visible_cards(UID, [row], owner=True))) is shown


@pytest.mark.parametrize('mark', [None, _mark(ids=['c'])])
@pytest.mark.parametrize('broken', [None, 'c', 7, {}, dict(id=['c'], start=0, end=1), dict(id=None, text='x')])
def test_a_line_that_is_none_stops_no_reader(store, mark, broken):
    card = _read(store, mark, lines=[broken, *LINES])
    ids = [line.get('id') for line in card['transcript_segments'] if isinstance(line, dict) and line.get('text') != 'x']
    assert [one for one in ids if isinstance(one, str)] == (['a'] if mark else ['a', 'c'])


@pytest.mark.parametrize('mark', [_mark(ids=['c']), _mark(start=_at(2), end=_at(3)), _mark(ids=['c', 'gone-too'])])
def test_a_list_leaves_the_named_line_out_without_a_read(store, mark):
    row = _stored(store, mark, apps_results=[dict(content='from every line')])
    shown = media_disclosure.without_named_lines(row)
    assert _ids(shown) == ['a'] and 'every line' not in str(shown)
    assert _ids(row) == ['a', 'c'] and row['structured'] == NOTES
    assert {key: shown[key] for key in ('id', 'status', 'started_at')} == {
        key: row[key] for key in ('id', 'status', 'started_at')
    }


@pytest.mark.parametrize('mark', [None, [], 'x', _mark(ids=['gone-too']), _mark(start=_at(5), end=_at(6))])
def test_a_list_keeps_the_card_that_stores_no_named_line(store, mark):
    row = _stored(store, mark)
    assert media_disclosure.without_named_lines(row) is row
    row.pop('transcript_segments')  # Read without its lines. What was written again stays.
    assert media_disclosure.without_named_lines(row) is row


def test_a_list_leaves_nothing_of_a_card_that_stores_only_named_lines(store):
    shown = media_disclosure.without_named_lines(_stored(store, _mark(start=_at(0), end=_at(9))))
    assert shown['transcript_segments'] == [] and 'every line' not in str(shown)


@pytest.mark.parametrize('listed', [app_list, app_folder])
def test_the_app_lists_leave_the_named_line_out(world, listed):
    assert 'Fresh words' in text(listed(world)) and 'Fresh title' in text(listed(world))
    world.rows['new'][UNMARKED] = _mark(ids=['s1'])
    answer = text(listed(world))
    assert '"new"' in answer and 'Fresh words' not in answer and 'Fresh title' not in answer


def test_a_mark_with_words_says_so_to_nobody(store):
    """The words are there for the builder. No reader returns them, nor the mark itself."""
    card = _read(store, _mark(ids=['c'], start=_at(2), end=_at(3), text='sealed'), **{CLEAN_OF: ['gone']})
    assert _ids(card) == ['a'] and not {UNMARKED, CLEAN_OF} & set(card) and 'sealed' not in str(card)
