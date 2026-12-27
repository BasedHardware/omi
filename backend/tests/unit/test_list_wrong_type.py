"""One stored value of the wrong type costs the apps' list at most its own card, never the page."""

import copy
import logging
from typing import List

import pytest
from pydantic import TypeAdapter

from database import conversations as db
from models.conversation import Conversation
from models.structured import Structured
from tests.unit.test_fsr_wq4_cursor import CountingQuery, rows
from tests.unit.test_home_hidden_run_pagination import (
    call_route,
    home_request,
    routes,
    stamp_compact_rows,
)  # noqa: F401

WIRE = TypeAdapter(List[Conversation])  # What the route's response_model checks.
MARK = 'synthetic-value'
WRONG = {
    'number': 7,
    'text': MARK,
    'list': [MARK],
    'map': {MARK: 1},
    'nothing': None,
    'bytes': b'\x00\xff',
    'yes': True,
}
NOTES = {'title': 'Synthetic title', 'overview': 'Synthetic overview', 'emoji': '🙂', 'category': 'work'}
# A document's own id is never stored wrong, and the order of the list is read from created_at before any card is.
FIELDS = sorted(set(Conversation.model_fields) - {'id', 'created_at'})


@pytest.fixture
def stored(monkeypatch):
    data = rows(3)
    for row in data:
        row.update(status='completed', updated_at=row['created_at'], finished_at=row['created_at'])
        row.update(structured=copy.deepcopy(NOTES))
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setattr(db, 'get_conversation_photos', lambda **_: [])

    def put(change, place=1):
        data[place].update(change)
        monkeypatch.setattr(db, 'db', CountingQuery(data))
        return data

    return put


@pytest.fixture
def home(routes):  # noqa: F811
    def read(**options):
        body, _ = call_route(routes, **{'request': home_request('legacy'), 'limit': 50, **options})
        return WIRE.validate_python(body), body

    return read


def ids(page):
    return [row.id if isinstance(row, Conversation) else row['id'] for row in page]


def fallbacks(caplog):
    return [text for record in caplog.records if 'conversation_field' in (text := record.getMessage())]


@pytest.mark.parametrize('field', FIELDS)
def test_no_field_costs_the_page(stored, home, field):
    for kind, value in WRONG.items():
        data = stored({field: copy.deepcopy(value)})
        assert ids(home()[0]) in (ids(data), [data[0]['id'], data[2]['id']]), kind


@pytest.mark.parametrize('part', sorted(Structured.model_fields))
def test_notes_lose_only_the_wrong_part(stored, home, part):
    for kind, value in WRONG.items():
        data = stored({'structured': {**NOTES, part: copy.deepcopy(value)}})
        served = home()[0]
        assert ids(served) == ids(data), kind
        for name in NOTES.keys() - {part}:
            assert getattr(served[1].structured, name) == NOTES[name], kind


@pytest.mark.parametrize(
    'change',
    [
        {'is_locked': MARK},
        {'visibility': MARK},
        {'record_lane_owner': {MARK: 1}},
        {'structured': [MARK]},
        {'structured': {**NOTES, 'title': 7}, 'is_locked': MARK},
        {'transcript_segments': 7},
        {'transcript_segments': [MARK]},
        {'external_data': MARK},
        {'batch_ambient_clock': {MARK: MARK}},  # A key that came with the data stays out of the log.
    ],
    ids='+'.join,
)
def test_a_card_whose_state_is_unknown_is_left_out_and_counted(stored, home, caplog, change):
    data = stored(change)
    before = copy.deepcopy(data)
    with caplog.at_level(logging.WARNING):
        assert ids(home()[0]) == [data[0]['id'], data[2]['id']]
    (counted,) = fallbacks(caplog)
    assert 'row_omitted' in counted and 'malformed' in counted
    assert MARK not in caplog.text and data[1]['id'] not in caplog.text
    assert data == before


HIDING_MARKS = [
    'is_locked',
    'discarded',
    'deleted',
    'recording',
    'hidden',
    'suppressed',
    'home_hidden',
    'pre_pairing_quarantined',
    'pre_pairing_quarantine_hold',
]


@pytest.mark.parametrize('compact', [False, True])
@pytest.mark.parametrize('mark', HIDING_MARKS)
def test_a_mark_that_hides_is_a_boolean_or_the_card_is_left_out(stored, home, monkeypatch, caplog, mark, compact):
    """The wire takes 0, 1, 'no' and 'yes' for a boolean, and drops the marks it does not know."""
    data = stored({})
    stamp_compact_rows(monkeypatch, data)
    request = home_request('legacy', compact=compact)
    for value in ('true', 'false', 'yes', 'no', '1', '0', 1, 0, 1.0, 0.0, '', [], {}, [True], {'a': True}):
        stored({mark: value})
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            assert ids(home(request=request)[0]) == [data[0]['id'], data[2]['id']], repr(value)
        # A mark that is set, though wrong, hid the card before it was looked at. The query itself asks for
        # discarded == False.
        if not value and (mark != 'discarded' or value == 0):
            (counted,) = fallbacks(caplog)
            assert 'row_omitted' in counted and f"['{mark}']" in caplog.text
    stored({mark: False})
    assert ids(home(request=request)[0]) == ids(data)
    stored({mark: None})
    assert (ids(home(request=request)[0]) == ids(data)) == (mark not in ('is_locked', 'discarded'))


@pytest.mark.parametrize('mark', HIDING_MARKS)
def test_a_wrong_mark_counts_for_more_than_wrong_notes(stored, home, mark):
    data = stored({mark: 0, 'structured': {**NOTES, 'title': 1}})
    assert ids(home()[0]) == [data[0]['id'], data[2]['id']]


def test_lost_parts_of_the_notes_are_counted_once_without_their_text(stored, home, caplog):
    data = stored({'structured': {**NOTES, 'title': {MARK: 1}, 'action_items': [{MARK: MARK}], 'events': MARK}})
    before = copy.deepcopy(data)
    with caplog.at_level(logging.WARNING):
        assert ids(home()[0]) == ids(data)
    (counted,) = fallbacks(caplog)
    assert 'field_omitted' in counted and 'malformed' in counted
    assert "['structured.action_items', 'structured.events', 'structured.title']" in caplog.text
    assert MARK not in caplog.text and data[1]['id'] not in caplog.text
    assert data == before


@pytest.mark.parametrize('change', [{'is_locked': MARK}, {'structured': 7}])
def test_the_page_is_filled_past_the_card(stored, home, change):
    """Released apps take a short page for the end of the list."""
    data = stored(change, place=0)
    assert ids(home(limit=2)[0]) == [data[1]['id'], data[2]['id']]


@pytest.mark.parametrize('limit', [50, 51])
def test_the_list_without_transcripts_goes_on(stored, home, monkeypatch, caplog, limit):
    data = stored({})
    stamp_compact_rows(monkeypatch, data)
    stored({'external_data': MARK})
    stored({'structured': {**NOTES, 'overview': 7}}, place=2)
    with caplog.at_level(logging.WARNING):
        served, body = home(request=home_request('legacy', compact=True), limit=limit)
    assert ids(served) == [data[0]['id'], data[2]['id']]
    assert served[1].structured.title and not served[1].structured.overview
    assert ('home_list_transcript_evidence' in body[0]) == (limit == 50)  # The long page is read again in full.
    assert {'row_omitted', 'field_omitted'} <= set(' '.join(fallbacks(caplog)).replace('=', ' ').split())


@pytest.mark.parametrize('place', [0, 1, 50])
@pytest.mark.parametrize('compact', [False, True])
def test_a_long_page_never_ends_short(home, monkeypatch, compact, place):
    """Released apps take a short page of this size for the end of the list, so the route refuses it."""
    data = rows(53)
    stamp_compact_rows(monkeypatch, data)
    for row in data:
        row.update(status='completed', updated_at=row['created_at'])
    data[place]['external_data'] = MARK
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    checked, check = [], db.prepare_app_card
    monkeypatch.setattr(db, 'prepare_app_card', lambda row, *a, **o: checked.append(row['id']) or check(row, *a, **o))
    served = home(request=home_request('legacy', compact=compact), limit=51)[0]
    assert ids(served) == [row['id'] for row in data if row is not data[place]][:51]
    # The short page stops at the card, and only the full one goes on.
    assert len(checked) == 52 + (place + 1 if compact else 0)


def test_the_capture_poll_goes_on(stored, home):
    data = stored({'status': 'in_progress', 'is_locked': MARK})
    stored({'status': 'in_progress'}, place=2)
    assert ids(home(limit=1, statuses='in_progress')[0]) == [data[2]['id']]


@pytest.mark.parametrize('field', ['started_at', 'finished_at', 'updated_at', 'has_photos'])
def test_a_card_that_never_got_a_field_stays(stored, home, caplog, field):
    data = stored({})
    data[1].pop(field)
    stored({})
    with caplog.at_level(logging.WARNING):
        assert ids(home()[0]) == ids(data)
    assert not fallbacks(caplog)


def test_an_ordinary_card_passes_as_it_is(stored, home, caplog):
    line = {'text': MARK, 'start': 0, 'end': 1, 'is_user': True}
    data = stored({'a_field_nobody_declared': MARK, 'transcript_segments': [line]})
    with caplog.at_level(logging.WARNING):
        served, body = home()
    assert ids(body) == ids(data) and not fallbacks(caplog)
    assert [(row.started_at, row.finished_at) for row in served] == [
        (row['started_at'], row['finished_at']) for row in data
    ]
    assert body[1]['a_field_nobody_declared'] == body[1]['transcript_segments'][0]['text'] == MARK
    assert body[1]['structured'] == NOTES


def test_the_stored_row_is_not_changed_and_its_lines_are_not_looked_at(stored):
    row = stored({'structured': {**NOTES, 'title': 7}, 'transcript_segments': [{'text': 7}]})[1]
    before = copy.deepcopy(row)
    card = db.prepare_app_card(row, 'u')
    assert row == before
    assert 'title' not in card['structured'] and card['transcript_segments'] == [{'text': 7}]


@pytest.mark.parametrize('read', [db.get_conversations, db.get_conversations_without_photos])
def test_other_readers_get_the_card_as_before(stored, caplog, read):
    """Apps of other makers, agents, exports and recaps have their own shapes, which may do without the field."""
    data = stored({'is_locked': MARK, 'audio_files': [{MARK: 1}], 'structured': {**NOTES, 'title': 7}})
    with caplog.at_level(logging.WARNING):
        listed = read('u', limit=50)
    assert ids(listed) == ids(data) and not fallbacks(caplog)
    assert (listed[1]['is_locked'], listed[1]['structured']['title']) == (MARK, 7)
    assert listed[1]['audio_files'] == [{MARK: 1}]
