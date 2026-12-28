"""What a deletion notes on the conversation beside it stays there through every later write.

A version that does not know the notes writes the same rows, during a release and after a way back. So this file uses
nothing that only the newer version has, and passes on both.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from database import conversations as conversations_db
from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from database import conversations_v3_processing as writers
from tests.unit import test_client_processing_finalize as finalize
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401
from utils.conversations.v3 import service

PATH = ('users', 'u', 'conversations', 'c')
MARKS = {
    'v3_clean_of_deletions': ['earlier'],
    'v3_cleaned_at': AT,
    'v3_beside_unmarked': [
        {'conversation_id': 'gone', 'ids': ['r-20']},
        {'conversation_id': 'gone', 'start': AT + timedelta(seconds=30), 'end': AT + timedelta(seconds=31)},
    ],
}


def card(**fields):
    return {
        'id': 'c',
        'v3_derived': True,
        'kind': 'conversation',
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=10),
        'status': 'completed',
        'tile_state': 'done',
        'sync_content_revision': 3,
        'v3_recording_ids': ['r'],
        'structured': {'title': 'A plan', 'overview': 'You made a plan.', 'sections': []},
        'transcript_segments': [{'id': 'r-0', 'text': 'speech for a synthetic plan', 'start': 0.0, 'end': 10.0}],
        **deepcopy(MARKS),
        **fields,
    }


def notes_token(client):
    until = datetime.now(timezone.utc) + timedelta(minutes=5)
    client.rows['users', 'u', leases.LEASE_COLLECTION, 'summary-c'] = {'token': 'token', 'until': until}


def writes_notes(client):
    notes_token(client)
    new = {'title': 'Another plan', 'overview': 'You changed it.', 'sections': []}
    read = store.user_conversations(client, 'u').document('c').get().update_time
    assert writers.store_summary('u', 'c', 'token', read, new, AT + timedelta(seconds=10), firestore_client=client)


def gives_notes_up(client):
    notes_token(client)
    known = writers.processing_hash(client.rows[PATH])
    writers.fail_processing('u', 'c', 'token', 3, content_hash=known, retryable=True, firestore_client=client)


def owner_edits_the_title(client):
    conversations_db.update_conversation_title('u', 'c', 'My plan')


def owner_edits_the_summary(client):
    assert conversations_db.update_conversation_summary('u', 'c', None, 'My words') == 'ok'


@pytest.mark.parametrize('write', [writes_notes, gives_notes_up, owner_edits_the_title, owner_edits_the_summary])
def test_a_later_write_keeps_them(monkeypatch, write):
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', None, raising=False)
    client = StrictFirestore()
    client.rows[PATH] = card(v3_process_pending=True)
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(conversations_db, '_sync_conversation_search_index', lambda *a, **kw: None)
    before = deepcopy(client.rows[PATH])
    write(client)
    after = client.rows[PATH]
    assert after != before and {key: after[key] for key in MARKS} == MARKS


def test_an_edited_line_keeps_them(monkeypatch):
    edited = finalize._install_text_edit_db(monkeypatch, card())
    assert (
        conversations_db.update_conversation_segment_text(finalize._UID, finalize._CONV_ID, 'r-0', 'a new text') == 'ok'
    )
    after = edited.rows['users', finalize._UID, 'conversations', finalize._CONV_ID]
    assert after != card() and {key: after[key] for key in MARKS} == MARKS


@pytest.mark.asyncio
async def test_a_builder_pass_keeps_them(builder, monkeypatch):  # noqa: F811
    committed, _ = builder
    recording = source(claims=[{'conversation_id': 'c', 'start': AT, 'end': AT + timedelta(seconds=10)}])
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': recording}, {'c': card()}, []))
    await service.reconcile('u')
    (written,) = [row for row in committed[-1][4] if row['id'] == 'c']  # The commit writes this row as a whole.
    assert written['v3_clean_of_deletions'] == ['earlier'] and written['v3_cleaned_at'] == AT
    assert [mark['conversation_id'] for mark in written['v3_beside_unmarked']] == ['gone', 'gone']
