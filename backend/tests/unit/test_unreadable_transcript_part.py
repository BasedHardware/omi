"""A conversation with an unreadable transcript part costs a list or a summary scan only itself."""

import logging
import random
from hashlib import sha256
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import conversations as db
from database import transcript_multipart as tm
from database import transcript_pointer
from tests.unit.test_conversations_v3_unopened import PendingScan, account, candidate  # noqa: F401
from tests.unit.test_fsr_wq4_cursor import CountingQuery, budget, rows
from tests.unit.test_go_written_multipart_transcript import _Store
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


def test_a_failed_part_read_still_fails_the_page(monkeypatch, lost):
    """An outage is not a damaged card: a page without it would look complete."""
    page(monkeypatch, lost[0])

    def unavailable(*_args, **_kwargs):
        raise ServiceUnavailable('synthetic')

    monkeypatch.setattr(_Store, 'get_all', unavailable)
    with pytest.raises(ServiceUnavailable):
        db.get_conversations_without_photos('u', limit=50)


def test_the_card_itself_and_its_export_still_fail(monkeypatch, lost):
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
