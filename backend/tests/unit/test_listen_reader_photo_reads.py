"""Listen-session readers never query the ``photos`` subcollection they don't use.

``get_last_completed_conversation`` (``send_last_conversation``) and
``get_processing_conversations`` (``process_pending``) are read once per
``ws:/v4/listen`` connect, and their only callers use each row's ``id``. Photo
hydration there cost one billed subcollection query per row that lacked the
``has_photos: False`` marker (pre-marker rows and photo rows) and fed nothing.

The conversation read that does hand photos onward (``get_conversation``) keeps
hydrating them, so an OpenGlass or reconnected photo conversation still loads
its photos.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

import database.conversations as conversations_db

UID = 'uid-photo-reads'
BACKEND = Path(__file__).resolve().parents[2]


class _PhotoDoc:
    def __init__(self, data: Dict[str, Any]):
        self._data = data

    def to_dict(self):
        return dict(self._data)


class _Snapshot:
    def __init__(self, data: Optional[Dict[str, Any]]):
        self._data = data
        self.exists = data is not None
        self.update_time = None

    def to_dict(self):
        return None if self._data is None else dict(self._data)


class _Store:
    def __init__(self, docs: Dict[str, Dict[str, Any]], photos: Dict[str, List[Dict[str, Any]]]):
        self.docs = docs
        self.photos = photos
        self.photo_queries: List[str] = []


class _PhotosCollection:
    def __init__(self, store: _Store, conversation_id: str):
        self._store = store
        self._conversation_id = conversation_id

    def stream(self):
        self._store.photo_queries.append(self._conversation_id)
        return [_PhotoDoc(p) for p in self._store.photos.get(self._conversation_id, [])]


class _ConversationRef:
    def __init__(self, store: _Store, conversation_id: str):
        self._store = store
        self._conversation_id = conversation_id

    def get(self, **_kwargs):
        return _Snapshot(self._store.docs.get(self._conversation_id))

    def collection(self, name: str):
        assert name == 'photos'
        return _PhotosCollection(self._store, self._conversation_id)


class _Query:
    def __init__(self, store: _Store, status: Optional[str] = None):
        self._store = store
        self._status = status

    def where(self, *, filter):  # noqa: A002 - mirrors the Firestore keyword
        assert filter.field_path == 'status' and filter.op_string == '=='
        return _Query(self._store, filter.value)

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, _count):
        return self

    def stream(self):
        rows = [d for d in self._store.docs.values() if d.get('status') == self._status]
        rows.sort(key=lambda d: d.get('created_at') or 0, reverse=True)
        return [_Snapshot(d) for d in rows]


class _Conversations(_Query):
    def document(self, conversation_id: str):
        return _ConversationRef(self._store, conversation_id)


class _FakeDB:
    def __init__(self, store: _Store):
        self._store = store

    def collection(self, name: str):
        assert name == 'users'
        store = self._store

        class _Users:
            def document(self, _uid):
                class _User:
                    def collection(self, sub):
                        assert sub == 'conversations'
                        return _Conversations(store)

                return _User()

        return _Users()


def _row(conversation_id: str, status: str, created_at: int, **extra) -> Dict[str, Any]:
    # No ``has_photos`` key: a pre-marker row, which @with_photos must probe.
    return {'id': conversation_id, 'status': status, 'created_at': created_at, 'title': 't', **extra}


@pytest.fixture
def store(monkeypatch):
    s = _Store(
        docs={
            'done-legacy': _row('done-legacy', 'completed', 2),
            'done-glass': _row('done-glass', 'completed', 1, has_photos=True),
            'proc-legacy': _row('proc-legacy', 'processing', 3),
            'proc-glass': _row('proc-glass', 'processing', 4, has_photos=True),
            'live-glass': _row('live-glass', 'in_progress', 5, has_photos=True),
            'live-legacy': _row('live-legacy', 'in_progress', 6),
        },
        photos={
            'done-glass': [{'id': 'p1', 'base64': 'aaa', 'description': 'desk'}],
            'proc-glass': [{'id': 'p2', 'base64': 'bbb', 'description': 'door'}],
            'live-glass': [{'id': 'p3', 'base64': 'ccc', 'description': 'street'}],
            'live-legacy': [{'id': 'p4', 'base64': 'ddd', 'description': 'pre-marker photo'}],
        },
    )
    monkeypatch.setattr(conversations_db, 'db', _FakeDB(s))
    return s


def test_last_completed_conversation_reads_no_photos(store):
    last = conversations_db.get_last_completed_conversation(UID)

    assert last is not None and last['id'] == 'done-legacy'
    assert store.photo_queries == []


def test_processing_conversations_read_no_photos_even_for_photo_rows(store):
    rows = conversations_db.get_processing_conversations(UID)

    assert sorted(r['id'] for r in rows) == ['proc-glass', 'proc-legacy']
    assert store.photo_queries == []


@pytest.mark.parametrize(
    'conversation_id, expected',
    [
        # OpenGlass conversation resumed on reconnect: the marker says photos exist.
        ('live-glass', ['street']),
        # Pre-marker row: no marker, so the subcollection is still probed and nothing is dropped.
        ('live-legacy', ['pre-marker photo']),
    ],
)
def test_get_conversation_still_hydrates_photos(store, conversation_id, expected):
    conversation = conversations_db.get_conversation(UID, conversation_id, firestore_client=_FakeDB(store))

    assert conversation is not None
    assert [p['description'] for p in conversation['photos']] == expected
    assert store.photo_queries == [conversation_id]


def test_get_conversation_skips_photos_for_marker_false_rows(store):
    store.docs['live-new'] = _row('live-new', 'in_progress', 7, has_photos=False)

    conversation = conversations_db.get_conversation(UID, 'live-new', firestore_client=_FakeDB(store))

    assert conversation is not None and conversation['photos'] == []
    assert store.photo_queries == []


def _subscripts_of(tree: ast.AST, name: str) -> set:
    keys = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == name:
            if isinstance(node.slice, ast.Constant):
                keys.add(node.slice.value)
            else:
                keys.add(None)
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == name:
            keys.add(f'.{node.attr}')
    return keys


READERS = ('get_last_completed_conversation', 'get_processing_conversations')


@pytest.fixture(scope='module')
def reader_references():
    """Product modules that reference each reader (module scope: one file scan)."""
    product = [*BACKEND.glob('*.py')]
    for package in ('database', 'routers', 'services', 'utils', 'models'):
        product.extend((BACKEND / package).rglob('*.py'))
    found: Dict[str, List[str]] = {reader: [] for reader in READERS}
    for path in sorted(product):
        rel = path.relative_to(BACKEND).as_posix()
        source = path.read_text()
        wanted = [reader for reader in READERS if reader in source]
        if rel == 'database/conversations.py' or not wanted:
            continue
        names = {
            n.attr if isinstance(n, ast.Attribute) else n.id
            for n in ast.walk(ast.parse(source))
            if isinstance(n, (ast.Attribute, ast.Name))
        }
        for reader in wanted:
            if reader in names:
                found[reader].append(rel)
    return found


@pytest.fixture(scope='module')
def listen_tree():
    return ast.parse((BACKEND / 'routers/listen/conversations.py').read_text())


@pytest.mark.parametrize(
    'reader, method, variable',
    [
        ('get_last_completed_conversation', 'send_last_conversation', 'last'),
        ('get_processing_conversations', 'process_pending', 'conversation'),
    ],
)
def test_listen_callers_use_only_the_row_id(reader_references, listen_tree, reader, method, variable):
    """Dropping hydration is safe only while the listen caller reads ``id`` alone.

    If a caller starts reading another field (e.g. ``photos``), or a second
    product caller appears, this fails and the reader's photo contract has to
    be revisited.
    """
    assert reader_references[reader] == ['routers/listen/conversations.py']

    methods = [n for n in ast.walk(listen_tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == method]
    assert len(methods) == 1
    body = methods[0]
    assert any(isinstance(n, ast.Attribute) and n.attr == reader for n in ast.walk(body))
    assert _subscripts_of(body, variable) == {'id'}
