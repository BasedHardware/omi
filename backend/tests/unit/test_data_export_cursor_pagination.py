from types import SimpleNamespace

import pytest

from database import action_items as action_items_db
from database import chat as chat_db
from database import conversations as conversations_db
from database import transcript_multipart, transcript_pointer


class _Doc:
    def __init__(self, doc_id):
        self.id = doc_id
        self.fields = {}

    def to_dict(self):
        return {'id': self.id, **self.fields}


class _Query:
    def __init__(self, docs, tracker, *, cursor=None, page_limit=None):
        self.docs = docs
        self.tracker = tracker
        self.cursor = cursor
        self.page_limit = page_limit

    def where(self, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, value):
        self.tracker['limits'].append(value)
        return _Query(self.docs, self.tracker, cursor=self.cursor, page_limit=value)

    def start_after(self, cursor):
        self.tracker['cursors'].append(cursor.id)
        return _Query(self.docs, self.tracker, cursor=cursor, page_limit=self.page_limit)

    def stream(self):
        docs = self.docs
        if self.cursor is not None:
            cursor_index = next(index for index, doc in enumerate(docs) if doc.id == self.cursor.id)
            docs = docs[cursor_index + 1 :]
        page = docs[: self.page_limit]
        self.tracker['page_sizes'].append(len(page))
        return page


class _Firestore:
    def __init__(self, count):
        self.tracker = {'limits': [], 'cursors': [], 'page_sizes': []}
        self.query = _Query([_Doc(f'doc-{index}') for index in range(count)], self.tracker)

    def collection(self, _name):
        return self

    def document(self, _doc_id):
        return self

    def order_by(self, *_args, **_kwargs):
        return self.query


def test_iter_all_conversations_uses_snapshot_cursor_pages(monkeypatch):
    client = _Firestore(5)
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', lambda data, _uid: data)

    rows = list(conversations_db.iter_all_conversations('uid', batch_size=2))

    assert [row['id'] for row in rows] == [f'doc-{index}' for index in range(5)]
    assert client.tracker == {
        'limits': [2, 2, 2],
        'cursors': ['doc-1', 'doc-3'],
        'page_sizes': [2, 2, 1],
    }


@pytest.mark.parametrize('expired_before_hydration', [True, False])
def test_export_refreshes_only_the_expired_multipart_row(monkeypatch, expired_before_hydration):
    client = _Firestore(3)
    stale = client.query.docs[1]
    stale.fields['transcript_segments'] = {'format': transcript_multipart.FORMAT}
    latest = _Doc(stale.id)
    latest.fields['transcript_segments'] = [{'text': 'latest revision'}]
    rereads = []
    hydrated = []
    now = [0.0]

    def refresh(*, timeout, retry):
        assert 0 < timeout <= transcript_multipart.READ_ATTEMPT_SECONDS
        assert retry is None
        rereads.append(stale.id)
        return latest

    def hydrate(data, _uid):
        hydrated.append(data['id'])
        if data.get('transcript_segments') == stale.fields['transcript_segments']:
            now[0] += transcript_multipart.READ_ATTEMPT_SECONDS
            raise transcript_pointer.MultipartPointerReadExpired('expired while hydrating')
        return data

    stale.reference = SimpleNamespace(get=refresh)
    monkeypatch.setattr(transcript_multipart, 'monotonic', lambda: now[0])
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', hydrate)

    export = conversations_db.iter_all_conversations('uid')
    first = next(export)
    if expired_before_hydration:
        now[0] += transcript_multipart.READ_ATTEMPT_SECONDS
    rows = [first, *export]

    assert [row['id'] for row in rows] == ['doc-0', 'doc-1', 'doc-2']
    assert rows[1]['transcript_segments'] == [{'text': 'latest revision'}]
    assert rereads == ['doc-1']
    assert hydrated.count('doc-1') == (1 if expired_before_hydration else 2)


def test_export_fails_explicitly_when_refreshed_multipart_row_cannot_be_read(monkeypatch):
    client = _Firestore(2)
    multipart = client.query.docs[1]
    multipart.fields['transcript_segments'] = {'format': transcript_multipart.FORMAT}
    rereads = []
    multipart.reference = SimpleNamespace(get=lambda **_opts: rereads.append(multipart.id) or multipart)

    def hydrate(data, _uid):
        if data['id'] == multipart.id:
            raise transcript_pointer.MultipartPointerReadExpired('expired while hydrating')
        return data

    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', hydrate)

    export = conversations_db.iter_all_conversations('uid')
    assert next(export)['id'] == 'doc-0'
    with pytest.raises(transcript_pointer.MultipartPointerReadExpired):
        next(export)
    assert rereads == ['doc-1']


def test_iter_all_messages_uses_snapshot_cursor_pages(monkeypatch):
    client = _Firestore(5)
    monkeypatch.setattr(chat_db, 'db', client)
    monkeypatch.setattr(chat_db, '_prepare_message_for_read', lambda data, _uid: data)

    rows = list(chat_db.iter_all_messages('uid', batch_size=2))

    assert [row['id'] for row in rows] == [f'doc-{index}' for index in range(5)]
    assert client.tracker == {
        'limits': [2, 2, 2],
        'cursors': ['doc-1', 'doc-3'],
        'page_sizes': [2, 2, 1],
    }


def test_iter_all_action_items_uses_snapshot_cursor_pages():
    client = _Firestore(2001)
    provenance = [{'kind': 'conversation', 'id': 'conv-1', 'scope': 'canonical'}]
    client.query.docs[0].fields['provenance'] = provenance
    client.query.docs[1].fields['deleted'] = True

    rows = list(action_items_db.iter_all_action_items('uid', firestore_client=client))

    assert [row['id'] for row in rows] == ['doc-0'] + [f'doc-{index}' for index in range(2, 2001)]
    assert rows[0]['provenance'] == provenance
    assert rows[0]['status'] == 'active'
    assert client.tracker == {
        'limits': [500, 500, 500, 500, 500],
        'cursors': ['doc-499', 'doc-999', 'doc-1499', 'doc-1999'],
        'page_sizes': [500, 500, 500, 500, 1],
    }


@pytest.mark.parametrize('missing', [False, True])
def test_export_checks_delete_intent_on_each_page_before_hydration(monkeypatch, missing):
    client = _Firestore(3)
    hydrated, observed, pages = [], [], []
    markers = SimpleNamespace(document=lambda cid: cid)

    def lookup(refs, field_paths, **kwargs):
        assert field_paths == ['id']
        pages.append(refs)
        return [
            SimpleNamespace(id=cid, exists=cid == 'doc-1') for cid in reversed(refs) if not missing or cid != 'doc-1'
        ]

    client.collection = lambda name: markers if name == 'deleted_conversations' else client
    monkeypatch.setattr(client, 'get_all', lookup, raising=False)
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(
        conversations_db, 'prepare_conversation_for_read', lambda data, _uid: hydrated.append(data['id']) or data
    )
    rows = conversations_db.iter_all_conversations(
        'uid', batch_size=2, include_recordings=True, on_read=observed.append
    )
    if missing:
        with pytest.raises(conversations_db.conversation_markers.ConversationMarkersUnavailable):
            list(rows)
        assert not hydrated
        assert pages == [['doc-0', 'doc-1']] * 2
        return
    assert [row['id'] for row in rows] == ['doc-0', 'doc-2'] == hydrated
    assert observed[1] == {'id': 'doc-1', 'deleted': True}
    assert pages == [['doc-0', 'doc-1'], ['doc-2']]
