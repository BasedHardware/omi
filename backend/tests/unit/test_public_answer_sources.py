"""An answer that anyone can open stays closed if something its conversations were made from can't be shown."""

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable
from google.cloud.firestore_v1 import DocumentReference

from database import public_sources, sync_capture_clock
from database.conversation_markers import ConversationMarkersUnavailable
from routers import chat, users
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore, FakeQuery, FakeSnapshot
from utils.conversations import media_disclosure

UID = 'synthetic-owner'
# Go reads the same cases: TestSharedFollowsWhatIsBehindASource (backend-go/internal/adapters/usercontentstore).
CASES = json.loads((Path(__file__).parents[3] / 'contracts/public_answer_sources.json').read_text('utf-8'))['cases']


def masked(row, paths):
    """The fields a real read with these paths returns."""
    kept = {}
    for path in paths:
        value, *names = row, *path.split('.')
        for name in names:
            value = value.get(name) if isinstance(value, dict) else None
        if value is not None:
            target = kept
            for name in names[:-1]:
                target = target.setdefault(name, {})
            target[names[-1]] = value
    return kept


class Store(FakeFirestore):
    left_out = unreadable = twice = signed_up = None

    def get_all(self, references, field_paths=None, **_options):
        self.reads = [*getattr(self, 'reads', []), *(reference.path for reference in references)]
        if self.unreadable in self.reads:
            raise ServiceUnavailable('synthetic outage')
        found = [reference.get() for reference in references if reference.path != self.left_out]
        rows = [
            FakeSnapshot(doc.reference.path, masked(doc.to_dict(), field_paths) if doc.exists else None)
            for doc in found
        ]
        return rows + [FakeSnapshot(row.reference.path, {}) for row in rows if row.reference.path == self.twice]


@pytest.fixture
def store(monkeypatch):
    stream = FakeQuery.stream
    monkeypatch.setattr(
        FakeQuery, 'stream', lambda query, **_options: iter(stream(query))
    )  # as the Firestore client does
    fake = Store()
    for module in (users, chat):
        monkeypatch.setattr(module, 'account_deletion_blocks_user_work', lambda _uid: False)
    monkeypatch.setattr(users.daily_summaries_db, 'db', fake)
    monkeypatch.setattr(chat.chat_db, 'db', fake)
    monkeypatch.setattr(sync_capture_clock, 'account_created_at', lambda _uid: fake.signed_up)
    monkeypatch.setattr(users, 'get_daily_summary_uid', lambda _summary_id: UID)
    share = {'uid': UID, 'display_name': 'Owner', 'message_ids': ['answer']}
    monkeypatch.setattr(chat, 'get_chat_share', lambda _token: share)
    return fake


def fill(store, case):
    store.docs[f'users/{UID}'] = case.get('user', {})
    store.docs[f'users/{UID}/conversations/live'] = {}
    store.signed_up = case.get('signed_up')
    for collection in ('conversations', 'deleted_conversations'):
        for key, row in copy.deepcopy(case.get(collection, {})).items():
            if row.get('owner_uid') == 'OWNER':
                row['owner_uid'] = UID
            store.docs[f'users/{UID}/{collection}/{key}'] = row


def recap(store, **fields):
    shown = {'id': 'recap', 'date': '2026-12-24', 'headline': 'A day', 'overview': 'Said', 'visibility': 'shared'}
    store.docs[f'users/{UID}/daily_summaries/recap'] = shown | fields
    return opened(users.router, '/v1/daily-summaries/recap/shared')


def answer(store, **fields):
    created = datetime(2026, 12, 24, tzinfo=timezone.utc)
    message = {'id': 'answer', 'text': 'A day', 'sender': 'ai', 'type': 'text', 'created_at': created}
    store.docs[f'users/{UID}/messages/answer'] = message | fields
    return opened(chat.router, '/v2/messages/shared/link')


def opened(router, path):
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app, raise_server_exceptions=False).get(path)
    assert ('A day' in response.text) == (response.status_code == 200)
    return response.status_code


def status(case):
    return 200 if case['shown'] else 503 if case.get('unclear') else 404


NAMED = {
    'recap': lambda store: recap(store, conversation_refs=[{'id': 'source'}]),
    'earlier-recap': lambda store: recap(
        store, conversation_refs=[{'id': 'live'}], earlier_recap_refs=[{'id': 'source'}]
    ),
    'chat': lambda store: answer(store, memories_id=['source']),
}


@pytest.mark.parametrize('place', NAMED)
@pytest.mark.parametrize('name', [name for name in CASES if 'recap' not in CASES[name]])
def test_what_is_behind_a_source_decides(store, name, place):
    fill(store, CASES[name])

    assert NAMED[place](store) == status(CASES[name])


@pytest.mark.parametrize('name', [name for name in CASES if 'recap' in CASES[name]])
def test_how_a_recap_names_its_sources(store, name):
    fill(store, CASES[name])

    assert recap(store, **CASES[name]['recap']) == status(CASES[name])


@pytest.mark.parametrize('place', NAMED)
@pytest.mark.parametrize('trouble', ['left_out', 'unreadable'])
@pytest.mark.parametrize('path', ['conversations/donor', 'deleted_conversations/donor'])
def test_a_piece_that_cannot_be_read_never_shows_the_answer(store, place, trouble, path):
    fill(store, CASES['merged in by sync'])
    setattr(store, trouble, f'users/{UID}/{path}')

    assert NAMED[place](store) == 503


@pytest.mark.parametrize('trouble', ['left_out', 'twice'])
@pytest.mark.parametrize('path', ['conversations/donor', 'deleted_conversations/donor'])
def test_an_answer_with_the_wrong_rows_is_refused(store, trouble, path):
    fill(store, CASES['an early one was merged in'])
    setattr(store, trouble, f'users/{UID}/{path}')

    with pytest.raises(ConversationMarkersUnavailable):
        public_sources.any_hidden(UID, {'source'}, set(), client=store)


def test_a_pairing_date_that_cannot_be_read_never_shows_the_answer(store, monkeypatch):
    fill(store, CASES['from after the pairing'])

    def unavailable(*_args, **_options):
        raise ServiceUnavailable('synthetic outage')

    monkeypatch.setattr(media_disclosure.pairing, 'resolve_pairing_anchor', unavailable)

    assert NAMED['recap'](store) == 503


def test_the_pairing_date_of_one_device_is_read_once(store, monkeypatch):
    new = CASES['from after the pairing']['conversations']['source']
    fill(store, {'conversations': {f'c{i}': new for i in range(5)}})
    asked = []
    anchor = datetime(2026, 12, 22, tzinfo=timezone.utc)
    monkeypatch.setattr(media_disclosure.pairing, 'resolve_pairing_anchor', lambda *a, **k: asked.append(a) or anchor)

    assert recap(store, conversation_refs=[{'id': f'c{i}'} for i in range(5)]) == 200
    assert len(asked) == 1


def test_a_mention_does_not_excuse_a_missing_end(store):
    call = {'type': 'toolCall', 'id': 'b', 'name': 'search', 'status': 'completed', 'output': '{"sourceId": "end"}'}
    assert answer(store, content_blocks=[call]) == 200, 'it may be no conversation at all'
    fill(store, {'conversations': {'source': {'deleted': True, 'sync_merged_into': 'end'}}})

    assert answer(store, memories_id=['source'], content_blocks=[call]) == 404
    merged = {**call, 'output': '{"sourceId": "source"}'}
    assert answer(store, content_blocks=[merged]) == 404, 'its own row says that it was one'


def test_a_document_reference_is_no_earlier_source(store):
    fill(store, {'conversations': {'live': {}}})
    reference = DocumentReference('users', 'other', 'conversations', 'live', client=None)

    assert recap(store, earlier_recap_refs=[reference]) == 503


def test_every_row_is_read_once(store):
    fill(store, CASES['two paths to one conversation'])

    assert recap(store, conversation_refs=[{'id': 'source'}], earlier_recap_refs=[{'id': 'end'}]) == 200
    assert len(store.reads) == len(set(store.reads)) == 8


def test_the_check_reads_what_the_pairing_rule_needs():
    assert set(media_disclosure.PAIRING_FIELDS) <= set(public_sources._FIELDS)
