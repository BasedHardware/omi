"""A conversation with an unreadable transcript part costs a list or a summary scan only itself."""

import logging
import random
from hashlib import sha256
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import conversations as db
from database import conversations_v3 as v3_store
from database import transcript_multipart as tm
from database import transcript_pointer
from tests.unit.test_conversations_v3_unopened import PendingScan, account, candidate  # noqa: F401
from tests.unit.test_fsr_wq4_cursor import CountingQuery, budget, rows
from tests.unit.test_go_written_multipart_transcript import _Store
from tests.unit.test_home_hidden_run_pagination import call_route, home_request, routes  # noqa: F401
from utils.conversations.v3 import service
from utils.home_feed import list_transcript

LOST = 'synthetic-lost-card'
ERROR = transcript_pointer.MultipartTranscriptUnreadable


@pytest.fixture
def lost(monkeypatch):
    """A valid manifest whose parts are gone, and the parts."""
    transcript_pointer.clear_memo()
    noise = random.Random(1)
    turns = [{'id': str(i), 'start': i, 'end': i + 1, 'text': noise.randbytes(60_000).hex()} for i in range(12)]
    row = {'id': LOST, 'data_protection_level': 'standard', 'transcript_segments': turns}
    write = tm.prepare_write('u', row, {}, row, prepared=True)
    monkeypatch.setattr(tm, 'get_data_plane_firestore_client', lambda: _Store({}))
    return {**row, 'transcript_segments': write['manifest'], 'transcript_segments_compressed': True}, write['writes']


def page(monkeypatch, lost_row, position=1):
    data = rows(3)
    data[position].update(lost_row)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    return [row['id'] for row in data if row['id'] != LOST]


@pytest.mark.parametrize('position', [0, 1, 2])
def test_a_list_leaves_out_only_the_unreadable_card(monkeypatch, caplog, lost, position):
    readable = page(monkeypatch, {**lost[0], 'has_photos': False}, position)
    with caplog.at_level(logging.WARNING):
        assert [row['id'] for row in db.get_conversations_without_photos('u', limit=50)] == readable
        monkeypatch.setattr(db, 'get_conversation_photos', lambda **_: [])
        assert [row['id'] for row in db.get_conversations('u', limit=50)] == readable
    logged = [record.getMessage() for record in caplog.records if 'multipart_transcript' in record.getMessage()]
    assert len(logged) == 2 and LOST not in ''.join(logged)


@pytest.mark.parametrize('compact', [False, True])
def test_the_home_reader_publishes_every_readable_card(monkeypatch, lost, compact):
    readable = page(monkeypatch, lost[0])
    if compact:
        # The projected page has no compact evidence for these rows, so it reads each of them in full.
        monkeypatch.setenv(list_transcript.CERTIFIED_OWNERS_ENV, sha256(b'u').hexdigest())
        monkeypatch.setattr(db, 'indexed_list_reads_enabled', lambda: True)
        monkeypatch.setattr(db.db, 'document', lambda key: db.db if key == 'u' else key)
        for row in db.db.data:
            row['updated_at'] = row['created_at']
    published = []
    db.get_conversations_without_photos(
        'u',
        limit=50,
        budget=budget(),
        metadata_only=True,
        list_fields_only=compact,
        on_prepared=lambda row, checkpoint: published.append((row, checkpoint['storage_rows'])),
    )
    assert [row['id'] for row, _ in published if row is not None] == readable
    # The offset still moves past the card that was left out.
    assert [count for _, count in published] == [1, 2, 3]


@pytest.mark.parametrize('compact, discarded', [(False, False), (True, False), (False, True)])
def test_a_big_page_is_filled_past_the_unreadable_card(monkeypatch, lost, routes, compact, discarded):  # noqa: F811
    """Released clients take a short page of this size for the end of the list."""
    data = rows(140)
    data[1].update(lost[0])
    for row in data:
        row.update(status='completed', updated_at=row['created_at'])
    readable = [row['id'] for row in data if row['id'] != LOST]
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)
    if compact:
        monkeypatch.setenv(list_transcript.CERTIFIED_OWNERS_ENV, sha256(b'u').hexdigest())
        monkeypatch.setattr(db, 'indexed_list_reads_enabled', lambda: True)
        monkeypatch.setattr(query, 'document', lambda key: query if key == 'u' else key)
    seen, offset, more = [], 0, 'true'
    while more == 'true':
        body, response = call_route(
            routes,
            request=home_request('legacy', compact=compact),
            limit=100,
            offset=offset,
            include_discarded=discarded,
        )
        seen.append([row['id'] for row in body])
        offset += int(response.headers['X-Omi-Conversation-Page-Size'])
        more = response.headers['X-Omi-Has-More']
    assert seen == [readable[:100], readable[100:]]


def test_a_failed_part_read_still_fails_the_page_and_the_scan(monkeypatch, account, lost):  # noqa: F811
    """An outage is not a damaged card: a page without it would look complete."""
    page(monkeypatch, lost[0])
    client = service.store.get_firestore_client()
    scan = PendingScan([candidate(**lost[0]), candidate(id='fine')])
    client.collection.return_value.document.return_value.collection.return_value = scan

    def unavailable(*_args, **_kwargs):
        raise ServiceUnavailable('synthetic')

    monkeypatch.setattr(_Store, 'get_all', unavailable)
    with pytest.raises(ServiceUnavailable):
        db.get_conversations_without_photos('u', limit=50)
    with pytest.raises(ServiceUnavailable):
        service.pending_processing('u')


def test_an_expired_part_read_is_not_a_damaged_card(monkeypatch, lost):
    def expired(*_args, **_kwargs):
        raise tm.MultipartReadExpired('synthetic')

    monkeypatch.setattr(_Store, 'get_all', expired)
    with pytest.raises(transcript_pointer.MultipartPointerReadExpired):
        db.prepare_listed_conversation(lost[0], 'u')


@pytest.mark.parametrize('kind', ['no parts', 'manifest'])
def test_the_account_builder_keeps_going_past_an_unreadable_recording(lost, kind):
    row = {**lost[0], 'started_at': 1}
    if kind == 'manifest':
        row['transcript_segments'] = {**row['transcript_segments'], 'parts': 'synthetic'}
    snapshot = SimpleNamespace(id=LOST, exists=True, update_time=1, to_dict=lambda: dict(row))
    assert v3_store.recording_input('u', snapshot)['_v3_unreadable'] is True


def test_an_ended_recording_without_its_words_keeps_its_end_marker(lost):
    assert db.end_record_repair('u', {**lost[0], db.v3_policy.END_RECORD: True}) is None


def test_a_recap_that_replaces_a_stored_one_needs_every_conversation(monkeypatch, lost):
    readable = page(monkeypatch, lost[0])
    monkeypatch.setattr(db, 'get_conversation_photos', lambda **_: [])
    assert [row['id'] for row in db.get_conversations('u')] == readable
    with pytest.raises(ERROR):
        db.get_conversations('u', complete=True)


def test_a_direct_read_and_an_export_never_look_complete(monkeypatch, lost):
    with pytest.raises(ERROR):
        db.prepare_conversation_for_read(lost[0], 'u')

    def snapshot(row):
        return SimpleNamespace(id=row['id'], to_dict=lambda: dict(row))

    stored = [snapshot({**lost[0], 'deleted': True}), snapshot({'id': 'kept'})]
    query = SimpleNamespace(stream=lambda: stored)
    for name in ('collection', 'document', 'order_by', 'limit'):
        setattr(query, name, lambda *_args, **_kwargs: query)
    monkeypatch.setattr(db, 'db', query)
    # A deleted card is never exported, so its missing parts cannot stop the export either.
    assert [row['id'] for row in db.iter_all_conversations('u')] == ['kept']
    stored[0] = snapshot(lost[0])
    with pytest.raises(ERROR):
        list(db.iter_all_conversations('u'))


def test_the_other_pending_summaries_still_run(account, caplog, lost):  # noqa: F811
    client = service.store.get_firestore_client()
    scan = PendingScan([candidate(**lost[0]), candidate(id='fine')])
    client.collection.return_value.document.return_value.collection.return_value = scan
    with caplog.at_level(logging.WARNING):
        assert [row['id'] for row in service.pending_processing('u')] == ['fine']
    logged = [record.getMessage() for record in caplog.records if 'pending_summary' in record.getMessage()]
    assert len(logged) == 1 and LOST not in logged[0]
