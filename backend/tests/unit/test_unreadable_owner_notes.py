"""Owner notes that don't decode cost their card in a list only these notes."""

import copy
import logging
import zlib

import pytest

from database import conversation_headroom
from database import conversations as db
from database.conversation_task_links import browse_candidate_page
from models.conversation_tasks import TaskConversationPageRequest
from tests.unit.test_fsr_wq4_cursor import CountingQuery, budget, rows
from tests.unit.test_home_hidden_run_pagination import call_route, home_request, routes  # noqa: F401
from utils import encryption
from utils.other import portability_read

NOTES = [{'note': 'synthetic-note'}]
DAMAGED = {
    'standard, not packed': ('standard', b'synthetic-note'),
    'standard, cut short': ('standard', zlib.compress(b'[{"note": "synthetic-note"')),
    'standard, not a list': ('standard', zlib.compress(b'"synthetic-note"')),
    'standard, no value': ('standard', None),
    'enhanced, not encrypted': ('enhanced', 'synthetic-note'),
    'enhanced, not packed': ('enhanced', encryption.encrypt(b'synthetic-note'.hex(), 'u')),
}


def stored(level, notes):
    data = rows(3)
    for row in data:
        row.update(status='completed', updated_at=row['created_at'], data_protection_level=level)
    data[1].update(user_corrections=notes, user_corrections_compressed=True)
    return data


@pytest.fixture(params=DAMAGED.values(), ids=DAMAGED)
def damaged(request, monkeypatch):
    data = stored(*request.param)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setattr(db, 'get_conversation_photos', lambda **_: [])
    return data


@pytest.mark.parametrize('read', [db.get_conversations, db.get_conversations_without_photos])
def test_a_list_keeps_the_card_and_counts_its_lost_notes(damaged, caplog, read):
    before = copy.deepcopy(damaged)
    with caplog.at_level(logging.WARNING):
        listed = read('u', limit=50)
    assert [row['id'] for row in listed] == [row['id'] for row in damaged]
    assert not {'user_corrections', 'user_corrections_compressed'} & listed[1].keys()
    counted = [text for record in caplog.records if 'field_omitted' in (text := record.getMessage())]
    assert len(counted) == 1 and damaged[1]['id'] not in counted[0]
    assert 'synthetic-note' not in counted[0]
    assert damaged == before


def test_the_apps_get_the_whole_page(damaged, monkeypatch, routes):  # noqa: F811
    body, _ = call_route(routes, request=home_request('legacy'), limit=50)
    assert [row['id'] for row in body] == [row['id'] for row in damaged]


def test_the_list_for_agents_keeps_the_card(damaged):
    page, more = browse_candidate_page(
        'u', TaskConversationPageRequest(), after=None, scope='s', budget=budget(), firestore_client=db.db
    )
    assert [row['id'] for _, row in page] == [row['id'] for row in damaged] and not more


@pytest.mark.parametrize('damaged', [v for k, v in DAMAGED.items() if 'list' not in k], indirect=True)
def test_a_read_of_the_row_alone_still_fails(damaged):
    """It may lead to a new summary or to new notes, and these would replace the stored ones."""
    with pytest.raises((ValueError, TypeError, zlib.error)):
        db.prepare_conversation_for_read(damaged[1], 'u')
    with pytest.raises((ValueError, TypeError, zlib.error)):
        db.get_conversations('u', limit=50, complete=True)


def test_an_export_never_loses_notes_in_silence(damaged, monkeypatch):
    monkeypatch.setattr(db, 'current_portability_read', lambda: object())
    monkeypatch.setattr(portability_read, 'current_portability_read', lambda: object())
    with pytest.raises((ValueError, TypeError, zlib.error, portability_read.PortabilityReadVerificationError)):
        db.prepare_listed_conversation(damaged[1], 'u')


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('packed', [False, True])
def test_readable_notes_stay_in_the_list(monkeypatch, caplog, level, packed):
    notes = db.encode_conversation_for_write('u', {'user_corrections': NOTES}, level)['user_corrections']
    if packed:
        notes = {conversation_headroom._BINARY: zlib.compress(notes)} if level == 'standard' else notes
    monkeypatch.setattr(db, 'db', CountingQuery(stored(level, notes)))
    with caplog.at_level(logging.WARNING):
        listed = db.get_conversations_without_photos('u', limit=50)
    assert listed[1]['user_corrections'] == NOTES
    assert not [record for record in caplog.records if 'field_omitted' in record.getMessage()]
