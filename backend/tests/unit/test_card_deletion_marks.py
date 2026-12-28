"""What a conversation says about lines that were deleted beside it, and what its reader makes of that."""

import asyncio
from copy import deepcopy
import logging
import time

from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import conversations as conversations_db
from database.conversation_disclosure import CLEAN_OF, CLEANED_AT, UNMARKED, UndecodedLines
from database.conversations_v3_fence import ProcessingPersistenceFenced
from models.conversation import SearchRequest
from routers import conversations as app_routes
from tests.unit.test_history_gate_surfaces import (  # noqa: F401
    UID as OWNER,
    app_folder,
    app_list,
    app_search,
    app_tasks_page,
    text,
    world,
)
from tests.unit.test_integration_deleted_pieces import SPEECH, _add, _at, _claim, _merge, _source
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from utils.conversations import media_disclosure
from utils.other.list_budget import ListReadBudget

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
    [
        None,
        [],
        _mark(ids=['gone-too']),
        '',
        0,
        {},
        'x',
        7,
        [7],
        [{}],
        _mark(ids='c'),
        _mark(ids=['a/c', '']),
        _mark(start=_at(2)),
    ]
    + [_mark(start=_at(3), end=_at(2)), _mark(start='x', end='y'), dict(ids=['c'])]
    # A time counts only as the timestamp the writer stores, and only with the deletion that took its words.
    + [_mark(start=_at(2).isoformat(), end=_at(3)), _mark(start=_at(2), end=_at(3).timestamp())]
    + [_mark(start='0001-01-01T00:00:00+01:00', end=_at(3))]
    + [
        [dict(start=_at(2), end=_at(3), **whose)]
        for whose in ({}, dict(conversation_id=''), dict(conversation_id='a/b'))
    ]
    + [[dict(start=_at(2), end=_at(3), conversation_id=whose)] for whose in (None, 7)],
)
def test_a_mark_that_names_no_stored_line_hides_nothing(store, mark, owner, caplog):
    """The living words of the conversation stay, also when nobody can tell what a mark means. That is counted."""
    with caplog.at_level(logging.WARNING):
        card = _read(store, mark, owner=owner)
    assert _ids(card) == ['a', 'c'] and card['structured'] == NOTES
    readable = mark in (None, [], _mark(ids=['gone-too']))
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


@pytest.mark.parametrize('mark', [None, [], 'x', _mark(ids=['gone-too']), _mark(start=_at(50), end=_at(60))])
def test_a_list_keeps_the_card_that_stores_no_named_line(store, mark):
    row = _stored(store, mark)
    assert media_disclosure.without_named_lines(row) is row
    row.pop('transcript_segments')  # Read without its lines, so it can hold what a mark names.
    named = mark == _mark(ids=['gone-too'])
    shown = media_disclosure.without_named_lines(row)
    assert ('every line' not in str(shown)) is named and (shown is row) is not named
    assert 'transcript_segments' not in shown


@pytest.mark.parametrize('lines', [LINES, None])
@pytest.mark.parametrize('start, end', [(1.2, 1.8), (5, 6)])
def test_a_deleted_time_beside_the_lines_takes_the_notes_on_the_page_and_in_a_list(store, start, end, lines):
    """Nobody could read what was said there, so the title can retell it. The lines themselves stay."""
    mark = _mark(start=_at(start), end=_at(end))
    row = _stored(store, mark, lines=lines)
    shown = media_disclosure.without_named_lines(row)
    assert 'every line' not in str(shown) and shown['transcript_segments'] == lines
    page = media_disclosure.project_card(UID, 'card', deepcopy(row), owner=True)
    assert 'every line' not in str(page) and (_ids(page) == ['a', 'c'] if lines else True)


def test_a_list_leaves_nothing_of_a_card_that_stores_only_named_lines(store):
    shown = media_disclosure.without_named_lines(_stored(store, _mark(start=_at(0), end=_at(9))))
    assert shown['transcript_segments'] == [] and 'every line' not in str(shown)


def exact_search(world):
    return app_search(world, query='conversation:new')


def word_search(world):
    """It quotes the lines that match."""
    return app_search(world, query='fresh words')


def speaker_browse(world):
    world.patch(app_routes.conversation_scan_db, speaker_browse_scan=lambda *_a, **_k: iter(world.list()))
    request = SearchRequest(query='', speaker_id='user')
    return asyncio.run(app_routes._search_conversation_page(request, OWNER, None, None))['items']


def task_candidates(world):
    """What the page of conversations with tasks searches through."""
    app_search(world)  # It puts the search in place.
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 30)
    page = app_routes._search_conversation_page(
        SearchRequest(query='zebra'), OWNER, None, None, candidate_budget=budget
    )
    return asyncio.run(page)['items']


def renamed(world):
    world.patch(conversations_db, update_conversation_title=lambda *_a: None)
    world.patch(app_routes, _require_shareable_conversation=lambda *_a: None)
    return app_routes.patch_conversation_title('new', 'x', uid=OWNER)


def starred(world):
    world.patch(conversations_db, set_conversation_starred=lambda *_a: None)
    world.patch(app_routes, _require_shareable_conversation=lambda *_a: None)
    return app_routes.set_conversation_starred('new', True, uid=OWNER)


APP_ANSWERS = [
    app_list,
    app_folder,
    app_search,
    exact_search,
    word_search,
    speaker_browse,
    task_candidates,
    app_tasks_page,
    renamed,
    starred,
]


@pytest.mark.parametrize('answered', APP_ANSWERS)
def test_no_answer_of_the_app_shows_the_named_line_or_a_note_from_it(world, answered):
    """The page itself reads the recordings. These answer from the stored row, the search with a piece of the line too."""
    world.rule = False
    before = text(answered(world))
    assert 'Fresh words' in before and 'Fresh title' in before
    world.rows['new'][UNMARKED] = _mark(ids=['s1'])
    answer = text(answered(world))
    assert '"new"' in answer and 'Fresh words' not in answer and 'Fresh title' not in answer
    assert 'Fresh overview' not in answer and 'Fresh app' not in answer
    assert 'Ancient words' in answer or 'Ancient' not in before


@pytest.mark.parametrize('gone', [None, '', 7, 'a/b', ['gone']])
def test_a_deletion_without_a_readable_id_is_cleaned_of_by_nobody(store, gone):
    """A list of what a card is clean of can hold such a value too. The two must not match."""
    card = media_disclosure.project_card(UID, 'card', _cleaned(store, 10, gone), owner=True)
    assert _ids(card) == ['a'] and 'every line' not in str(card)


def _cleaned(store, end, gone='gone'):
    """A card whose notes were written again without the deleted piece at 2 to 3. It claims its time up to ``end``."""
    row = _add(store, 'card', speech=LINES[:1], sources=['source'], **{CLEAN_OF: [gone]})
    _source(store, 'source', [_claim('card', 0, 2), _claim('card', 3, end)], deleted_spans=[_claim(gone, 2, 3)])
    row.update(structured=NOTES, transcript_segments=LINES[:1], transcript_segments_compressed=False)
    return row


@pytest.mark.parametrize('end, shown', [(10, True), (9, False)])
def test_notes_written_again_are_shown_only_when_all_the_rest_is_the_cards(store, end, shown):
    card = media_disclosure.project_card(UID, 'card', _cleaned(store, end), owner=True)
    assert _ids(card) == ['a'] and ('every line' in str(card)) is shown


@pytest.mark.parametrize('structured', [None, 'x', ['x'], 7])
def test_notes_of_another_kind_break_no_page(store, structured):
    row = {**_cleaned(store, 10), 'structured': structured}
    card = media_disclosure.project_card(UID, 'card', row, owner=True)
    assert _ids(card) == ['a'] and card['structured']['title'] == ''


def test_a_card_less_a_named_line_replaces_the_copy_a_client_holds(store, monkeypatch):
    """The mark can come with a write of the recording alone. A client keeps the copy with the later revision."""
    row = _stored(store, _mark(ids=['c']), updated_at=_at(20))
    monkeypatch.setattr(media_disclosure, '_revision', lambda _doc: _at(500))
    assert media_disclosure.project_card(UID, 'card', row, owner=True)['updated_at'] == _at(500)


def test_the_owners_list_reads_the_lines_of_a_card_that_names_only_an_id(store):
    full = _stored(store, _mark(ids=['c']), external_data={}, sync_merged_from=[])
    row = {key: value for key, value in full.items() if key != 'transcript_segments'}
    asked = []
    (card,) = media_disclosure.visible_cards(UID, [row], owner=True, load=lambda ids: asked.append(ids) or [full])
    assert asked == [['card']] and _ids(card) == ['a'] and 'every line' not in str(card)


def test_a_mark_with_words_says_so_to_nobody(store):
    """The words are there for the builder. No reader returns them, nor the mark itself."""
    card = _read(store, _mark(ids=['c'], start=_at(2), end=_at(3), text='sealed'), **{CLEAN_OF: ['gone']})
    assert _ids(card) == ['a'] and not {UNMARKED, CLEAN_OF} & set(card) and 'sealed' not in str(card)


@pytest.mark.parametrize(
    'mark, second, stays',
    [(_mark(ids=['c']), 6, True), (_mark(ids=['c', 'word']), 6, False), (_mark(start=_at(2), end=_at(3)), 6, True)]
    + [(_mark(start=_at(2), end=_at(3)), second, False) for second in (2, 2.5, 3)]
    + [(_mark(ids=['c']), second, False) for second in (0, 10, 11)],
)
def test_a_word_at_a_single_instant_stays_unless_the_deleted_time_reaches_it(store, mark, second, stays):
    """Speech recognition can time a word so. On an edge nobody can tell on which side it was said."""
    word = dict(SPEECH[0], id='word', start=second, end=second)
    row = _stored(store, mark, lines=[*LINES, word])
    page = media_disclosure.project_card(UID, 'card', deepcopy(row), owner=True)
    assert ('word' in _ids(page)) is stays and 'c' not in _ids(page)
    if mark[0].get('ids') == ['c']:
        return  # A list takes only the named lines, whatever their times are.
    assert ('word' in _ids(media_disclosure.without_named_lines(row))) is stays


@pytest.mark.parametrize('owner', [True, False])
@pytest.mark.parametrize('sources', [None, []])
@pytest.mark.parametrize(
    'mark, left',
    [(_mark(ids=['c']), ['a']), (_mark(start=_at(2), end=_at(3)), ['a']), (_mark(ids=['gone-too']), None)]
    + [(_mark(start=_at(50), end=_at(60)), None), (_mark(ids=['a', 'c']), [])],
)
def test_a_card_without_recordings_leaves_out_the_lines_it_names(store, mark, left, sources, owner):
    row = _stored(store, mark, external_data={}, sync_merged_from=[])
    row['v3_recording_ids'] = sources
    page = media_disclosure.project_card(UID, 'card', row, owner=owner)
    listed = media_disclosure.visible_cards(UID, [row], owner=owner)
    if left is None:
        assert page is row and listed == [row]
    elif not left:
        assert page is None and 'every line' not in str(listed)
    else:
        assert _ids(page) == left and 'every line' not in str(page)
        assert [_ids(card) for card in listed] == [left] and 'every line' not in str(listed)


def test_a_list_drops_every_text_about_the_whole_card(store):
    told = {
        'user_title': 'from every line', 'user_overview': 'from every line', 'user_corrections': [{'x': 'from every line'}],
        'user_corrections_compressed': b'from every line', 'plugins_results': ['from every line'],
        'apps_results': ['from every line'], 'live_summary': {'x': 'from every line'},
    }  # fmt: skip
    shown = media_disclosure.without_named_lines(_stored(store, _mark(ids=['c']), **told))
    assert 'every line' not in str(shown) and not set(told) & set(shown)


@pytest.mark.parametrize('owner', [True, False])
def test_a_page_of_a_card_without_recordings_in_an_account_without_deletions(store, owner):
    """Nobody has to look a marker up to know the line that the card itself names."""
    row = _stored(store, _mark(ids=['c']), external_data={}, sync_merged_from=[])
    del row['v3_recording_ids']
    (card,) = media_disclosure.visible_cards(UID, [row], owner=owner)
    assert _ids(card) == ['a'] and 'every line' not in str(card)


def _plain(store, **fields):
    """A card without recordings that stores a line it names."""
    known = dict(external_data={}, sync_merged_from=[], starred=True, updated_at=_at(20))
    row = _stored(store, _mark(ids=['c']), **(known | fields))
    del row['v3_recording_ids']
    return row


@pytest.mark.parametrize('owner', [True, False])
@pytest.mark.parametrize('merged', [{}, _merge('first')])
def test_the_page_of_a_card_without_recordings_replaces_the_copy_a_client_holds(store, merged, owner):
    """Less a line it keeps its date and its star. Without a date a client would keep the whole card."""
    read = media_disclosure.read_card(UID, 'card', _plain(store, external_data=merged), owner=owner)
    assert _ids(read.view) == ['a'] and read.cut and read.holds_deleted
    assert read.view['updated_at'] == _at(20) and read.view['starred'] is True


@pytest.mark.parametrize('owner', [True, False])
def test_only_the_owners_list_dates_a_card_without_recordings_less_a_line(store, owner):
    (card,) = media_disclosure.visible_cards(UID, [_plain(store)], owner=owner)
    assert _ids(card) == ['a'] and ('updated_at' in card) is owner


def test_the_owner_reads_a_merged_card_without_recordings_without_a_look_at_its_sources(store, monkeypatch):
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', None)
    read = media_disclosure.read_card(UID, 'card', _plain(store, external_data=_merge('first')), owner=True)
    assert _ids(read.view) == ['a']


def test_the_owners_list_asks_for_the_lines_of_such_a_card_too(store):
    """A list row without its lines and without recordings needs no other look when the account has no deletion."""
    full = _stored(store, _mark(ids=['c']))
    del full['v3_recording_ids']
    row, asked = {key: value for key, value in full.items() if key != 'transcript_segments'}, []
    (card,) = media_disclosure.visible_cards(UID, [row], owner=True, load=lambda ids: asked.append(ids) or [full])
    assert asked == [['card']] and _ids(card) == ['a'] and 'every line' not in str(card)


@pytest.mark.parametrize('owner', [True, False])
@pytest.mark.parametrize('mark, ends', [(_mark(ids=['gone-too']), 0), (_mark(start=_at(50), end=_at(60)), 1)])
def test_a_card_without_recordings_is_shown_as_stored_whatever_its_clock_says(store, mark, ends, owner):
    """It stores no line that its mark names, and nothing else can take one from it."""
    row = _stored(store, mark)
    row.update(v3_recording_ids=None, finished_at=_at(ends))
    assert media_disclosure.project_card(UID, 'card', row, owner=owner) == row


@pytest.mark.parametrize('owner', [True, False])
@pytest.mark.parametrize(
    'clocks', [{}, dict(started_at=None, finished_at=None), dict(started_at=_at(10), finished_at=_at(0))]
)
def test_a_named_line_is_left_out_whatever_the_clocks_of_the_card_say(store, clocks, owner):
    row = _stored(store, _mark(ids=['c']), external_data={}, sync_merged_from=[])
    row.update(v3_recording_ids=None, client_processing={'overview': 'from every line'}, **clocks)
    page = media_disclosure.project_card(UID, 'card', deepcopy(row), owner=owner)
    assert _ids(page) == ['a'] and 'every line' not in str(page)
    shown = media_disclosure.without_named_lines(row)
    assert _ids(shown) == ['a'] and 'every line' not in str(shown)


def test_a_deleted_time_counts_for_a_card_that_ends_before_it_starts(store):
    row = _stored(store, _mark(start=_at(2), end=_at(3)))
    row.update(started_at=_at(0), finished_at=_at(-5))
    shown = media_disclosure.without_named_lines(row)
    assert 'c' not in _ids(shown) and 'every line' not in str(shown)
    assert media_disclosure.read_card(UID, 'card', row, owner=True).holds_deleted


def test_a_deleted_time_between_the_lines_takes_the_notes_of_a_card_that_ends_before_it_starts(store):
    row = _stored(store, _mark(start=_at(1.2), end=_at(1.8)))
    row.update(started_at=_at(0), finished_at=_at(-5))
    shown = media_disclosure.without_named_lines(row)
    assert _ids(shown) == ['a', 'c'] and 'every line' not in str(shown)


@pytest.mark.parametrize('lines, away, shown', [(LINES, 50, LINES), (LINES, 2, []), ([], 50, [])])
def test_the_lines_tell_of_a_card_that_ends_before_it_starts(store, lines, away, shown):
    """Its own clock says nothing. A time that was deleted elsewhere in its recording takes nothing that it says."""
    row = _stored(store, None, lines=lines, external_data={}, sync_merged_from=[])
    row.update(started_at=_at(0), finished_at=_at(-5))
    store._rows['source']['deleted_spans'] = [_claim('gone', away, away + 1)]
    cards = media_disclosure.visible_cards(UID, [row], owner=True)
    assert [line for card in cards for line in card['transcript_segments']] == shown
    assert ('every line' in str(cards)) is bool(shown)


@pytest.mark.parametrize('ends, whole', [(-5, False), (5, True)])
@pytest.mark.parametrize('clock', [{}, dict(start=1), dict(start=None, end=2), dict(start=True, end=2)])
def test_a_line_without_a_time_may_be_of_any_time_where_the_card_has_none_either(store, clock, ends, whole):
    """A deleted time beside the card is not of a card that says when it was."""
    row = _stored(store, None, lines=[LINES[0], dict(id='x', text='no clock', **clock)])
    row.update(started_at=_at(0), finished_at=_at(ends))
    store._rows['source']['deleted_spans'] = [_claim('gone', 50, 51)]
    assert media_disclosure.text_is_whole(UID, 'card', row) is whole


def test_a_line_that_only_touches_a_deleted_time_is_not_of_it(store):
    row = _stored(store, None)
    store._rows['source']['deleted_spans'] = [_claim('gone', 1, 2)]
    assert not media_disclosure.read_card(UID, 'card', row, owner=True).holds_deleted
    # The card itself names a time only when the words there could not be read. A line of it can hold them.
    row[UNMARKED] = _mark(start=_at(1), end=_at(2))
    assert media_disclosure.read_card(UID, 'card', row, owner=True).holds_deleted


def test_nothing_is_saved_when_nobody_can_read_what_was_deleted_since(store, monkeypatch):
    row = _stored(store, None)
    refuse = media_disclosure.refuse_deleted_text(UID, 'card', deepcopy(row))
    refuse(None)

    def unavailable(*_, **__):
        raise ServiceUnavailable('synthetic')

    monkeypatch.setattr(media_disclosure, '_marked_now', unavailable)
    with pytest.raises(ProcessingPersistenceFenced, match='deletion_state_unreadable'):
        refuse(None)


@pytest.mark.parametrize(
    'mark, whole', [(_mark(ids=['c']), False), (_mark(start=_at(2), end=_at(3)), False), (None, True)]
)
def test_lines_that_could_not_be_decoded_can_hold_the_named_one(store, mark, whole):
    """An empty transcript says that no line is left. One that could not be decoded says nothing."""
    undecoded, empty = _stored(store, mark, lines=UndecodedLines()), _stored(store, mark, lines=[])
    assert (media_disclosure.without_named_lines(undecoded) is undecoded) is whole
    assert media_disclosure.read_card(UID, 'card', undecoded, owner=True).holds_deleted is not whole
    if mark == _mark(ids=['c']):
        assert media_disclosure.without_named_lines(empty) is empty


@pytest.mark.parametrize('mark', [[{}], ['bad'], 'broken', dict(ids=['x']), _mark(ids=['gone-too'])])
def test_a_mark_that_says_nothing_of_the_card_brings_back_no_word(store, mark):
    """A word at one instant stays only on a card with a mark that counts. This one was hidden before."""
    lines = [LINES[0], dict(SPEECH[0], id='word', start=1.5, end=1.5)]

    def shown(mark):
        row = _stored(store, mark, lines=lines)
        store._rows['source']['deleted_spans'] = [_claim('gone', 2, 3)]
        return _ids(media_disclosure.project_card(UID, 'card', row, owner=True))

    assert shown(mark) == shown(None) == ['a']


@pytest.mark.parametrize('second', [3, 3.5])
def test_a_named_time_after_the_end_of_the_card_takes_a_word_said_there(store, second):
    word = dict(SPEECH[0], id='word', start=second, end=second)
    row = _stored(store, _mark(start=_at(second), end=_at(5)), lines=[LINES[0], word])
    row['finished_at'] = _at(3)
    assert _ids(media_disclosure.without_named_lines(row)) == ['a']
    assert media_disclosure.read_card(UID, 'card', row, owner=True).holds_deleted


@pytest.mark.parametrize('spans, said', [((0.3, 1), (0.1, 0.1 + 0.2)), ((2, 3), (1, 2.0000001))])
def test_a_list_and_the_page_compare_the_same_seconds(store, spans, said):
    line = dict(SPEECH[0], id='edge', start=said[0], end=said[1])
    row = _stored(store, _mark(start=_at(spans[0]), end=_at(spans[1])), lines=[line, dict(LINES[1], start=5, end=6)])
    row['finished_at'] = _at(60)
    page = media_disclosure.project_card(UID, 'card', deepcopy(row), owner=True)
    assert _ids(media_disclosure.without_named_lines(row)) == _ids(page) == ['c']
    assert media_disclosure.read_card(UID, 'card', row, owner=True).holds_deleted


@pytest.mark.parametrize('second, holds', [(1.9, False), (2, True), (2.5, True), (3, True), (3.1, False)])
def test_nothing_is_made_from_a_word_on_the_edge_of_a_deleted_time(store, second, holds):
    word = dict(SPEECH[0], id='word', start=second, end=second)
    row = _stored(store, _mark(start=_at(2), end=_at(3)), lines=[LINES[0], word])
    assert ('word' not in _ids(media_disclosure.without_named_lines(row))) is holds


@pytest.mark.parametrize('broken', [dict(start=True, end=2), dict(start=2, end=False), dict(start='2', end=3), {}])
def test_a_line_whose_times_say_nothing_goes_with_a_deleted_time_that_reaches_the_card(store, broken):
    row = _stored(
        store, _mark(start=_at(2), end=_at(3)), lines=[LINES[0], dict(id='odd', text='from every line', **broken)]
    )
    shown = media_disclosure.without_named_lines(row)
    assert 'every line' not in str(shown)


@pytest.mark.parametrize('notes', [False, 0, '', [], None])
def test_notes_that_are_none_say_nothing(store, notes):
    row = _stored(store, _mark(ids=['c']))
    row['structured'] = notes
    assert _ids(media_disclosure.without_named_lines(row)) == ['a']
    assert _ids(media_disclosure.project_card(UID, 'card', row, owner=True)) == ['a']
