"""Portability export must carry verified plaintext, never ciphertext.

These tests seed documents through the production write/encrypt helpers and run
the real bulk readers against a fake Firestore authority, so a decrypt fallback
returning ciphertext or a wrong-owner key fails the export instead of shipping
a silently truncated or ciphertext-bearing archive.
"""

from __future__ import annotations

import base64
import json
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import _client as database_client
from database import chat as chat_db
from database import conversation_disclosure
from database import conversations as conversations_db
from database import memories as memories_db
from routers import users as users_router
from services.users import data_export
from services.users import data_export_registry as registry
from utils.conversations.media_disclosure import CardRead, CardUnreadable
from utils import encryption
from utils.memory import memory_service as memory_service_module
from utils.memory.memory_service import MemoryService
from utils.other.portability_read import PortabilityReadVerificationError
from utils.support import dsar_coverage

UID = 'uid1'
OTHER_UID = 'uid2'
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

SEGMENTS = [{'text': 'hello export world', 'speaker': 'SPEAKER_0', 'start': 0.0, 'end': 1.0}]
SPEAKER_MAP = {'SPEAKER_0': {'person_id': 'person1'}}
PNG_BYTES = b'\x89PNG\r\n\x1a\npng-bytes'
MEMORY_CONTENT = 'the user likes plain croissants'
MEMORY_EVIDENCE = [{'evidence_id': 'ev1', 'independence_group': 'g1', 'source_type': 'conversation'}]
CHAT_TEXT = 'chat message plaintext'


class _DocRef:
    def __init__(self, path: str, db: '_FakeDb' | None = None, doc_id: str = ''):
        self.path = path
        self._db = db
        self._doc_id = doc_id

    def collection(self, name: str) -> '_Query':
        return _Query(self._db.nested.get((self._doc_id, name), []) if self._db else [])


class _Doc:
    def __init__(self, payload: Dict[str, Any], doc_id: str, path: str, db: '_FakeDb'):
        self._payload = payload
        self.id = doc_id
        self.reference = _DocRef(path, db, doc_id)

    def to_dict(self):
        return self._payload


class _Query:
    """Minimal ordered query: where/order/limit/start_after are no-ops over the fixture docs."""

    def __init__(self, docs: List[_Doc]):
        self._docs = docs

    def document(self, cid):
        return cid

    def where(self, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, _n):
        return self

    def start_after(self, _cursor):
        return self

    def select(self, _fields):
        return self

    def stream(self, **_kwargs):
        yield from self._docs


class _UserDocument:
    def __init__(self, db: '_FakeDb', uid: str):
        self._db = db
        self._uid = uid

    def collection(self, name: str) -> _Query:
        docs = [
            _Doc(payload, str(payload.get('id', f'{name}-{i}')), f'users/{self._uid}/{name}/{i}', self._db)
            for i, payload in enumerate(self._db.collections.get(name, []))
        ]
        return _Query(docs)


class _UsersCollection:
    def __init__(self, db: '_FakeDb'):
        self._db = db

    def document(self, uid: str) -> _UserDocument:
        return _UserDocument(self._db, uid)


class _FakeDb:
    """Firestore stand-in: owner subcollections, a photos collection group, and document refs."""

    def __init__(self):
        self.collections: Dict[str, List[Dict[str, Any]]] = {}
        self.photos: List[_Doc] = []
        self.nested: Dict[tuple, List[_Doc]] = {}

    def collection(self, name: str) -> _UsersCollection:
        assert name == 'users'
        return _UsersCollection(self)

    def get_all(self, refs, field_paths, **kwargs):
        assert field_paths == ['id']
        marked = {d['id'] for d in self.collections.get('deleted_conversations', [])}
        return [SimpleNamespace(id=cid, exists=cid in marked) for cid in refs]

    def collection_group(self, name: str) -> _Query:
        assert name == 'photos'
        return _Query(self.photos)

    def document(self, path: str) -> _DocRef:
        return _DocRef(path)


def _photo_doc(uid: str, conversation_id: str, photo_id: str, payload: Dict[str, Any]) -> _Doc:
    return _Doc(payload, photo_id, f'users/{uid}/conversations/{conversation_id}/photos/{photo_id}', None)


def _encrypted_conversation(uid: str = UID) -> Dict[str, Any]:
    return conversations_db.encode_conversation_for_write(
        uid,
        {
            'id': 'conv1',
            'created_at': NOW,
            'transcript_segments': SEGMENTS,
            'manual_speaker_assignments': SPEAKER_MAP,
            'data_protection_level': 'enhanced',
        },
        'enhanced',
    )


def _encrypted_photo(uid: str = UID) -> Dict[str, Any]:
    return conversations_db.prepare_photo_for_write(
        {
            'id': 'photo1',
            'base64': base64.b64encode(PNG_BYTES).decode('ascii'),
            'content_type': 'image/png',
            'created_at': NOW,
        },
        uid,
        'enhanced',
    )


def _encrypted_message(uid: str = UID) -> Dict[str, Any]:
    return chat_db._encrypt_chat_data(
        {
            'id': 'msg1',
            'text': CHAT_TEXT,
            'created_at': NOW,
            'data_protection_level': 'enhanced',
        },
        uid,
    )


def _encrypted_memory(uid: str = UID) -> Dict[str, Any]:
    return memories_db._encrypt_memory_data(
        {
            'id': 'mem1',
            'content': MEMORY_CONTENT,
            'evidence': list(MEMORY_EVIDENCE),
            'category': 'interesting',
            'visibility': 'private',
            'created_at': NOW,
            'updated_at': NOW,
            'data_protection_level': 'enhanced',
        },
        uid,
    )


def _install_memory_history(monkeypatch, raw_memories: List[Dict[str, Any]]):
    """Feed the real MemoryService history scan through faked Firestore pages only."""
    service = MemoryService()
    cursors = [(NOW, str(raw.get('id'))) for raw in raw_memories]
    monkeypatch.setattr(memory_service_module, 'iter_authoritative_product_memory_items', lambda **_kwargs: iter([]))
    monkeypatch.setattr(
        memories_db,
        'scan_memories_updated_at_page',
        lambda _uid, **_kwargs: (list(raw_memories), cursors, True),
    )
    monkeypatch.setattr(memories_db, 'scan_memories_created_at_page', lambda _uid, **_kwargs: ([], [], True))
    service.canonical_statuses = MagicMock(return_value={})
    monkeypatch.setattr(data_export, 'MemoryService', MagicMock(return_value=service))


@pytest.fixture
def fake_db(monkeypatch):
    db = _FakeDb()
    monkeypatch.setattr(database_client, 'db', db)
    monkeypatch.setattr(database_client, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(conversations_db, 'db', db)
    monkeypatch.setattr(chat_db, 'db', db)
    monkeypatch.setattr(data_export, 'get_user_profile', MagicMock(return_value={'name': 'u'}))
    monkeypatch.setattr(data_export, 'get_people', MagicMock(return_value=[]))
    monkeypatch.setattr(data_export, 'export_plugin_user_state', MagicMock(return_value={}))
    monkeypatch.setattr(data_export, 'iter_all_action_items', MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export, '_list_user_collections', lambda _uid: [])
    monkeypatch.setattr(data_export, '_iter_user_child_collections', lambda *_args, **_kwargs: iter(()))
    _install_memory_history(monkeypatch, [])
    return db


def _export_body(streaming: bool) -> str:
    if streaming:
        return ''.join(data_export.iter_user_data_export_streaming(UID))
    return ''.join(data_export.iter_user_data_export(UID))


def _populate_encrypted_sections(db: _FakeDb) -> None:
    db.collections['conversations'] = [_encrypted_conversation()]
    db.photos = [_photo_doc(UID, 'conv1', 'photo1', _encrypted_photo())]
    db.collections['messages'] = [_encrypted_message()]
    db.collections['frame_requests'] = [
        {
            'id': 'fr1',
            'state': 'completed',
            'cleanup_state': 'deleted',
            'storage_id': 'obj-1',
            'created_at': NOW,
        }
    ]


@pytest.mark.parametrize('streaming', [True, False], ids=['streaming', 'legacy'])
def test_export_decrypts_all_encrypted_field_families(fake_db, monkeypatch, streaming):
    _populate_encrypted_sections(fake_db)
    _install_memory_history(monkeypatch, [_encrypted_memory()])

    payload = json.loads(_export_body(streaming))

    conversation = payload['conversations'][0]
    assert conversation['transcript_segments'] == SEGMENTS
    assert conversation['manual_speaker_assignments'] == SPEAKER_MAP

    manifest = payload['conversation_photo_manifest'][0]
    assert base64.b64decode(manifest['bytes_base64']) == PNG_BYTES

    memory = payload['memories'][0]
    assert memory['content'] == MEMORY_CONTENT
    evidence = memory['evidence'][0]
    for key, value in MEMORY_EVIDENCE[0].items():
        assert evidence[key] == value

    assert payload['chat_messages'][0]['text'] == CHAT_TEXT
    assert payload['frame_requests'][0]['id'] == 'fr1'
    if streaming:
        assert payload['export_complete'] is True


def test_late_sections_follow_chat_messages_in_both_variants(fake_db, monkeypatch):
    _populate_encrypted_sections(fake_db)

    streaming_body = _export_body(True)
    streaming_payload = json.loads(streaming_body)
    assert streaming_body.endswith(',\n  "export_complete": true\n}\n')
    assert list(streaming_payload)[-6:] == [
        'chat_messages',
        'conversation_photo_manifest',
        'frame_requests',
        'nested_records',
        'export_manifest',
        'export_complete',
    ]

    legacy_payload = json.loads(_export_body(False))
    assert 'export_complete' not in legacy_payload
    assert list(legacy_payload)[-5:] == [
        'chat_messages',
        'conversation_photo_manifest',
        'frame_requests',
        'nested_records',
        'export_manifest',
    ]


def _corrupt(payload: Dict[str, Any], field: str) -> Dict[str, Any]:
    corrupted = dict(payload)
    value = corrupted[field]
    corrupted[field] = value[:-4] + ('AAAA' if not value.endswith('AAAA') else 'BBBB')
    return corrupted


def _seed_tampered_family(fake_db: _FakeDb, monkeypatch, family: str, tamper: str) -> None:
    owner = OTHER_UID if tamper == 'wrong_owner' else UID
    corrupt = tamper == 'corrupt'
    if family == 'transcript':
        doc = _encrypted_conversation()
        if corrupt:
            doc = _corrupt(doc, 'transcript_segments')
        elif tamper == 'wrong_owner':
            doc['transcript_segments'] = _encrypted_conversation(uid=OTHER_UID)['transcript_segments']
        fake_db.collections['conversations'] = [doc]
    elif family == 'manual_speakers':
        doc = _encrypted_conversation()
        if corrupt:
            doc = _corrupt(doc, 'manual_speaker_assignments')
        elif tamper == 'wrong_owner':
            doc['manual_speaker_assignments'] = _encrypted_conversation(uid=OTHER_UID)['manual_speaker_assignments']
        fake_db.collections['conversations'] = [doc]
    elif family == 'photo':
        doc = _encrypted_photo(uid=owner)
        fake_db.photos = [_photo_doc(UID, 'conv1', 'photo1', _corrupt(doc, 'base64') if corrupt else doc)]
    elif family == 'chat':
        doc = _encrypted_message(uid=owner)
        fake_db.collections['messages'] = [_corrupt(doc, 'text') if corrupt else doc]
    elif family == 'memory_content':
        doc = _encrypted_memory()
        if corrupt:
            doc = _corrupt(doc, 'content')
        elif tamper == 'wrong_owner':
            doc['content'] = _encrypted_memory(uid=OTHER_UID)['content']
        _install_memory_history(monkeypatch, [doc])
    elif family == 'memory_evidence':
        doc = _encrypted_memory()
        if corrupt:
            doc = _corrupt(doc, 'evidence')
        elif tamper == 'wrong_owner':
            doc['evidence'] = _encrypted_memory(uid=OTHER_UID)['evidence']
        _install_memory_history(monkeypatch, [doc])
    else:
        raise AssertionError(f'unknown family {family}')


@pytest.mark.parametrize('streaming', [True, False], ids=['streaming', 'legacy'])
@pytest.mark.parametrize('tamper', ['wrong_owner', 'corrupt'])
@pytest.mark.parametrize(
    'family',
    ['transcript', 'manual_speakers', 'photo', 'chat', 'memory_content', 'memory_evidence'],
)
def test_tampered_encrypted_family_fails_export(fake_db, monkeypatch, family, tamper, streaming):
    _seed_tampered_family(fake_db, monkeypatch, family, tamper)

    expected_error = ValueError if family == 'transcript' else PortabilityReadVerificationError
    parts = []
    with pytest.raises(expected_error):
        if streaming:
            for chunk in data_export.iter_user_data_export_streaming(UID):
                parts.append(chunk)
        else:
            data_export.iter_user_data_export(UID)
    assert not ''.join(parts).endswith(',\n  "export_complete": true\n}\n')


@pytest.mark.parametrize('streaming', [True, False], ids=['streaming', 'legacy'])
def test_malformed_decrypted_memory_evidence_fails_under_export(fake_db, monkeypatch, streaming):
    raw = _encrypted_memory()
    raw['evidence'] = encryption.encrypt('not-json-evidence', UID)
    _install_memory_history(monkeypatch, [raw])

    with pytest.raises(json.JSONDecodeError):
        if streaming:
            for _ in data_export.iter_user_data_export_streaming(UID):
                pass
        else:
            data_export.iter_user_data_export(UID)

    prepared = memories_db.prepare_memory_for_read(raw, UID)
    assert prepared['evidence'] == raw['evidence']


def test_display_fallback_reads_still_tolerate_bad_ciphertext_outside_export(fake_db):
    photo = _corrupt(_encrypted_photo(), 'base64')
    prepared = conversations_db.prepare_photo_for_read(photo, UID)
    assert prepared['base64'] == photo['base64']

    message = _corrupt(_encrypted_message(), 'text')
    prepared_message = chat_db.decrypt_message_payload(message, UID)
    assert prepared_message['text'] == message['text']


def test_late_image_read_does_not_block_text_sections(fake_db, monkeypatch):
    _populate_encrypted_sections(fake_db)
    entered = threading.Event()
    release = threading.Event()

    def _gated_photos(uid):
        assert release.wait(timeout=10), 'photo gate never released'
        entered.set()
        yield 'conv1', conversations_db.prepare_photo_for_read(_encrypted_photo(), uid)

    monkeypatch.setattr(
        data_export.conversations_db, 'iter_all_conversation_photos', MagicMock(side_effect=_gated_photos)
    )

    parts = []
    done = threading.Event()
    error: List[BaseException] = []

    def _consume():
        try:
            for chunk in data_export.iter_user_data_export_streaming(UID):
                parts.append(chunk)
        except BaseException as exc:
            error.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=_consume)
    worker.start()
    try:
        for _ in range(1000):
            body = ''.join(parts)
            if '"chat_messages"' in body:
                break
            if done.wait(timeout=0.01):
                break
        body = ''.join(parts)
        assert '"chat_messages"' in body
        assert '"memories"' in body
        assert '"task_data"' in body
        assert 'conversation_photo_manifest' not in body
        assert 'image_manifest' not in body
        assert not entered.is_set()
    finally:
        release.set()
    done.wait(timeout=10)
    worker.join(timeout=10)
    assert not error
    body = ''.join(parts)
    assert 'conversation_photo_manifest' in body
    assert body.endswith(',\n  "export_complete": true\n}\n')


def test_failing_image_section_yields_no_completion(fake_db, monkeypatch):
    _populate_encrypted_sections(fake_db)

    def _failing_photos(uid):
        yield 'conv1', conversations_db.prepare_photo_for_read(_encrypted_photo(), uid)
        raise RuntimeError('photo stream failed')

    monkeypatch.setattr(
        data_export.conversations_db, 'iter_all_conversation_photos', MagicMock(side_effect=_failing_photos)
    )

    parts = []
    with pytest.raises(RuntimeError, match='photo stream failed'):
        for chunk in data_export.iter_user_data_export_streaming(UID):
            parts.append(chunk)

    body = ''.join(parts)
    assert '"chat_messages"' in body
    assert not body.endswith(',\n  "export_complete": true\n}\n')


@pytest.mark.parametrize('path', ['app', 'stream', 'support'])
def test_orphan_attachments_honor_delete_intent_before_bytes(fake_db, monkeypatch, path):
    from utils.support import dsar_export

    fake_db.collections['deleted_conversations'] = [{'id': 'removed'}]
    fake_db.photos = [_photo_doc(UID, 'removed', 'photo', {'storage_id': 'photo-object'})]
    fake_db.collections['frame_requests'] = [
        dict(id='frame', state='attached', conversation_id='removed', storage_id='frame-object')
    ]
    monkeypatch.setattr(conversations_db, 'prepare_photo_for_read', lambda *_: pytest.fail('unexpected photo read'))
    monkeypatch.setattr(data_export, 'download_frame_request_pixels', lambda *_: pytest.fail('unexpected pixel read'))
    body = ''.join(dsar_export._export_chunks(UID)) if path == 'support' else _export_body(path == 'stream')
    payload = json.loads(body)
    assert 'conversation_photo_manifest' not in payload
    assert 'frame_requests' not in payload


@pytest.mark.parametrize('stream', ['true', 'false'])
@pytest.mark.parametrize('source', ['removed', 'conv1', None])
def test_export_route_leaves_out_text_that_can_come_from_deleted_conversations(fake_db, monkeypatch, stream, source):
    """A live source does not vouch for the text: an edit keeps the page it replaced, whoever that page was about."""
    written = {
        'knowledge_nodes',
        'knowledge_edges',
        'entity_pages',
        'wrapped',
        'daily_summaries',
        'open_loops',
        'review_proposals',
        'review_answers',
        'review_changes',
        'proactivity_items',
    }
    own = {'folders', 'meetings', 'files', 'chat_sessions', 'x_posts', 'phone_numbers', 'proactivity_preferences'}
    fake_db.collections['deleted_conversations'] = [{'id': 'removed'}]
    fake_db.collections['conversations'] = [_encrypted_conversation(), {'id': 'removed', 'transcript_segments': []}]
    for name in written:
        fake_db.collections[name] = [
            {'id': 'row', 'before': f'{name} erased words', **({'conversation_id': source} if source else {})}
        ]
    for name in own:
        fake_db.collections[name] = [{'id': 'own', 'title': f'{name} own'}]
    monkeypatch.setattr(data_export, '_list_user_collections', lambda uid: list(fake_db.collections))
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: UID

    response = TestClient(app).get(f'/v1/users/export?stream={stream}')

    assert response.status_code == 200
    payload = response.json()
    assert payload.get('export_complete', True) is True
    assert 'erased words' not in response.text
    # What the user made or connected stays whole.
    assert {name: payload['other_data'][name] for name in own} == {name: fake_db.collections[name] for name in own}
    # The file and the support README name every section that is missing, in the same words.
    labels = {name: label for group in dsar_coverage._GROUPS for name, label in group.items()}
    about = payload['export_manifest']['about']
    assert 'Not included for now' in about and 'not been deleted from your account' in about
    assert written <= payload['export_manifest']['left_out'].keys()
    assert [name for name in written if labels[name] not in about] == []


GONE = ['removed', 'purged', 'erased', 'merged-away', 'merged-twice']
# Still in the app after losing a part to a deletion: quotes from these are not safe.
CUT = ['cut', 'beside', 'beside-erased', 'merged-cut', 'merged-cut-twice']
# Every conversation the app still has, and whether the file marks rows made from it.
STAYS = {
    'live': None,
    'merged': None,
    'merged-long-ago': None,
    'unmerged': None,
    **dict.fromkeys(['partial', 'concealed', 'circular', *CUT], True),
}
# Nothing is missing from the text of these.
WHOLE = [source for source, marked in STAYS.items() if not marked]
SOURCES = [*GONE, *STAYS]


def _seed_sources(db: _FakeDb, monkeypatch) -> None:
    """One conversation in each state a derived row can point at."""

    def card(cid: str, **fields: Any) -> Dict[str, Any]:
        return {'id': cid, 'created_at': NOW, 'started_at': NOW, 'transcript_segments': SEGMENTS, **fields}

    cut = {'start': NOW + timedelta(seconds=5), 'end': NOW + timedelta(seconds=9)}
    lines = [*SEGMENTS, {**SEGMENTS[0], 'text': 'erased line', 'start': 6.0, 'end': 7.0}]
    db.collections['deleted_conversations'] = [{'id': 'removed'}, {'id': 'purged'}]
    db.collections['conversations'] = [
        card('live'),
        card('merged-cut-twice', deleted=True, sync_merged_into='merged-cut'),
        card('merged-long-ago', deleted=True, sync_merged_into='merged'),
        card('removed'),  # deleted, while its document still waits for cleanup; 'purged' has none left
        card('erased', deleted=True, v3_audio_erased=True),  # erased along with another one, so it has no marker
        card('merged', deleted=True, sync_merged_into='live'),
        card('unmerged', sync_merged_into='removed'),  # the merge was undone, and only its target is left behind
        card('circular', deleted=True, sync_merged_into='circular'),  # damaged
        card('merged-away', deleted=True, sync_merged_into='merged-twice'),
        card('merged-twice', deleted=True, sync_merged_into='removed'),
        card('merged-cut', deleted=True, sync_merged_into='cut'),
        card('beside-erased', v3_recording_ids=['erased']),
        card('cut', transcript_segments=lines, deleted_spans=[cut]),
        card('beside', v3_recording_ids=['old-shared']),  # shared a recording with a conversation that was deleted
        card('partial', v3_recording_ids=['locked']),  # nothing was deleted here
        card('concealed', hidden=True),
        card('locked', recording=True, claims=[{'conversation_id': 'partial'}]),
        card(
            'shared',
            recording=True,
            transcript_segments=lines,
            claims=[{'conversation_id': 'beside'}],
            deleted_spans=[cut],
        ),
        card('old-shared', recording=True, deleted=True, sync_merged_into='shared'),
    ]
    marked = {row['id'] for row in db.collections['deleted_conversations']}
    monkeypatch.setattr(conversation_disclosure.conversation_tombstones, 'is_deleted', lambda _uid, cid: cid in marked)
    monkeypatch.setattr(data_export, 'read_card', lambda _uid, cid, *_args, **_kwargs: CardRead({'id': cid}))
    monkeypatch.setattr(data_export, '_list_user_collections', lambda uid: list(db.collections))


def _get_export(stream: str, *, complete: bool = True) -> tuple[Dict[str, Any], str]:
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: UID
    response = TestClient(app).get(f'/v1/users/export?stream={stream}')
    assert response.status_code == 200
    payload = response.json()
    assert payload.get('export_complete', True) is complete
    return payload, response.text


@pytest.mark.parametrize('streaming', [True, False])
@pytest.mark.parametrize('photo', [True, False])
def test_missing_stored_image_is_a_permanent_gap_without_a_retry(fake_db, monkeypatch, streaming, photo):
    row = {'id': 'image', 'conversation_id': 'parent', 'storage_id': 'known', 'state': 'uploaded'}
    if photo:
        fake_db.photos = [_photo_doc(UID, 'parent', 'image', row)]
    else:
        fake_db.collections['frame_requests'] = [row]
    fetch = MagicMock(side_effect=data_export.NotFound('internal-object-path'))
    monkeypatch.setattr(data_export, 'download_frame_request_pixels', fetch)
    body = _export_body(streaming)
    payload = json.loads(body)
    assert fetch.call_count == 1 and 'internal-object-path' not in body
    assert payload['export_complete'] is False
    assert payload['export_issues'] == {'An image file could not be found.': 1}
    assert not {'export_error', 'retry_after_seconds'} & payload.keys()
    image = payload['conversation_photo_manifest'][0] if photo else payload['frame_requests'][0]['image_manifest']
    assert image['bytes_available'] is False and image['bytes_unavailable_reason'] == 'missing_object'
    assert 'export_manifest' in payload


@pytest.mark.parametrize('streaming', [True, False])
@pytest.mark.parametrize('same_file', [True, False])
def test_missing_image_is_counted_once_per_object_across_sections(fake_db, monkeypatch, streaming, same_file):
    photo = {'id': 'photo', 'storage_id': 'first'}
    fake_db.photos = [_photo_doc(UID, 'parent', 'photo', photo)]
    fake_db.collections['frame_requests'] = [
        {
            'id': 'frame',
            'conversation_id': 'parent',
            'state': 'attached',
            'storage_id': 'first' if same_file else 'second',
        }
    ]
    fetch = MagicMock(side_effect=data_export.NotFound('unavailable'))
    monkeypatch.setattr(data_export, 'download_frame_request_pixels', fetch)
    result = json.loads(_export_body(streaming))
    assert result['export_complete'] is False
    assert result['export_issues'] == {'An image file could not be found.': 1 if same_file else 2}
    assert fetch.call_count == (1 if same_file else 2)
    assert result['conversation_photo_manifest'][0]['bytes_unavailable_reason'] == 'missing_object'
    assert result['frame_requests'][0]['image_manifest']['bytes_unavailable_reason'] == 'missing_object'


def test_slow_marker_scan_retries_only_the_unfinished_page(fake_db, monkeypatch):
    page_size = data_export._export_iterators.MARKER_PAGE_SIZE
    now = [0.0]
    monkeypatch.setattr(data_export.rpc_deadline, 'now', lambda: now[0])
    starts = []

    class Markers:
        def select(self, fields):
            assert fields == ['id']
            return self

        def order_by(self, field):
            assert field == '__name__'
            return self

        def limit(self, count):
            assert count == page_size
            self.start = 0
            return self

        def document(self, key):
            return key

        def start_after(self, cursor):
            self.start = int(cursor['__name__']) + 1
            return self

        def stream(self, *, retry, timeout):
            assert retry is None and 0 < timeout <= 5
            starts.append(self.start)
            now[0] += 3
            if len(starts) == 2:
                yield _Doc({'id': 'already-hidden'}, '0200', '', fake_db)
                raise TimeoutError
            for i in range(self.start, min(2 * page_size + 1, self.start + page_size)):
                yield _Doc({}, f'{i:04d}', '', fake_db)

    original = _UserDocument.collection
    monkeypatch.setattr(
        _UserDocument,
        'collection',
        lambda self, name: Markers() if name == 'deleted_conversations' else original(self, name),
    )
    ids = set(data_export._export_marker_ids(UID))
    assert starts == [0, page_size, page_size, 2 * page_size]
    assert now[0] == 12
    assert ids == {f'{i:04d}' for i in range(2 * page_size + 1)} | {'already-hidden'}


@pytest.mark.parametrize('streaming', [True, False])
@pytest.mark.parametrize('section', ['conversations', 'photos', 'frame_requests'])
def test_invalid_parent_is_permanent_and_never_requests_another_download(fake_db, monkeypatch, streaming, section):
    if section == 'photos':
        fake_db.photos = [_photo_doc(UID, 'private-parent', 'p', {'id': 'p'})]
    elif section == 'frame_requests':
        fake_db.collections[section] = [{'id': 'f', 'state': 'completed', 'conversation_id': 'private-parent'}]
    else:
        fake_db.collections[section] = [{'id': 'private-parent', 'created_at': NOW}]

    def check(uid, ids):
        if ids:
            raise data_export.InvalidConversationReference('private-parent')
        return set()

    monkeypatch.setattr(conversations_db, 'export_deleted_ids', check)
    body = _export_body(streaming)
    payload = json.loads(body)
    assert 'private-parent' not in body
    assert payload['export_complete'] is False
    assert payload['export_issues'] == {'A conversation link was invalid.': 1}
    assert not {'export_error', 'retry_after_seconds'} & payload.keys()


def test_export_read_budget_limits_sdk_calls_and_restores_the_client(monkeypatch):
    from types import SimpleNamespace

    api = SimpleNamespace(get_document=MagicMock(side_effect=[TimeoutError(), TimeoutError(), None]))
    monkeypatch.setattr(database_client, '_firestore_client', SimpleNamespace(_firestore_api=api))

    def profile(uid):
        client = database_client.get_firestore_client()
        return client._firestore_api.get_document(retry='sdk-default', timeout=60)

    monkeypatch.setattr(data_export, 'get_user_profile', profile)
    raw = api.get_document
    payload = json.loads(_export_body(True))
    assert payload['export_complete'] is False
    assert raw.call_count == 2
    for call in raw.call_args_list:
        assert call.kwargs['retry'] is None
        assert 0 < call.kwargs['timeout'] <= 5
    api.get_document(timeout=60)
    assert raw.call_args.kwargs == {'timeout': 60}


def test_card_batch_get_has_no_sdk_retry_and_one_shared_deadline(fake_db, monkeypatch):
    fake_db.collections['conversations'] = [
        {'id': 'card', 'created_at': NOW, 'v3_recording_ids': ['source'], 'transcript_segments': SEGMENTS}
    ]
    original = fake_db.get_all
    calls = []

    def batch(refs, field_paths, **options):
        if 'recording' in field_paths:
            calls.append(options)
            raise TimeoutError
        return original(refs, field_paths, **options)

    monkeypatch.setattr(fake_db, 'get_all', batch)
    payload = json.loads(_export_body(True))
    assert payload['export_error'] == 'temporary_read_failure'
    assert payload['export_complete'] is False
    assert len(calls) == 2
    assert all(call['retry'] is None and 0 < call['timeout'] <= 5 for call in calls)


@pytest.mark.parametrize('stream', ['true', 'false'])
@pytest.mark.parametrize('section', ['conversation_photo_manifest', 'frame_requests'])
@pytest.mark.parametrize('after_row', [True, False])
def test_attachment_marker_failure_always_ends_at_a_record_boundary(fake_db, monkeypatch, stream, section, after_row):
    parents = ['verified', 'unverified'] if after_row else ['unverified']
    if section == 'frame_requests':
        fake_db.collections[section] = [
            {'id': f'frame-{parent}', 'state': 'completed', 'conversation_id': parent} for parent in parents
        ]
    else:
        fake_db.photos = [_photo_doc(UID, parent, parent, {'id': parent}) for parent in parents]

    def check(uid, ids):
        if 'unverified' in ids:
            raise data_export.ConversationMarkersUnavailable('private-read-path')
        return set()

    monkeypatch.setattr(conversations_db, 'export_deleted_ids', check)
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: UID
    response = TestClient(app).get(f'/v1/users/export?stream={stream}')
    assert 'private-read-path' not in response.text and 'unverified' not in response.text
    if stream == 'true':
        assert response.status_code == 200
        payload = response.json()
        assert payload['export_error'] == 'temporary_read_failure'
        assert payload['retry_after_seconds'] == 5
        assert payload['export_complete'] is False
        assert [item['conversation_id'] for item in payload.get(section, [])] == (['verified'] if after_row else [])
    else:
        assert response.status_code == 503
        assert response.headers['Retry-After'] == '5'
        assert 'content-disposition' not in response.headers


@pytest.mark.parametrize('stream', ['true', 'false'])
@pytest.mark.parametrize('recovers', [True, False])
def test_export_visibility_read_retries_once_before_a_retryable_response(fake_db, monkeypatch, stream, recovers):
    row = {
        'id': 'hidden-until-verified',
        'created_at': NOW,
        'v3_recording_ids': ['rec'],
        'transcript_segments': SEGMENTS,
    }
    fake_db.collections['conversations'] = [row]
    read = MagicMock(side_effect=[CardUnreadable(), CardRead(row) if recovers else CardUnreadable()])
    monkeypatch.setattr(data_export, 'read_card', read)
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: UID
    response = TestClient(app).get(f'/v1/users/export?stream={stream}')
    assert read.call_count == 2
    if recovers:
        assert response.status_code == 200
        payload = response.json()
        assert payload.get('export_complete', True) is True
        assert [c['id'] for c in payload['conversations']] == [row['id']]
        assert 'export_error' not in payload
        return
    assert row['id'] not in response.text and SEGMENTS[0]['text'] not in response.text
    if stream == 'true':
        assert response.status_code == 200
        payload = response.json()
        assert payload['export_error'] == 'temporary_read_failure'
        assert payload['retry_after_seconds'] == 5
        assert payload['export_complete'] is False
        assert 'memories' not in payload
    else:
        assert response.status_code == 503
        assert response.headers['Retry-After'] == '5'
        assert 'content-disposition' not in response.headers


@pytest.mark.parametrize('streaming', [False, True])
@pytest.mark.parametrize('stage', ['profile', 'markers'])
def test_export_visibility_stops_at_a_record_boundary_on_read_failure(fake_db, monkeypatch, streaming, stage):
    attempts = 0

    def fail(*args, marker_after=None):
        nonlocal attempts
        attempts += 1
        raise TimeoutError('private-path')

    if stage == 'profile':
        monkeypatch.setattr(data_export, 'get_user_profile', fail)
    else:
        monkeypatch.setattr(data_export, '_iter_user_subcollection', fail)
    if streaming:
        body = _export_body(True)
        result = json.loads(body)
        assert result['export_complete'] is False
        assert result['export_error'] == 'temporary_read_failure'
        assert result['retry_after_seconds'] == 5
        assert 'private-path' not in body and 'memories' not in result
        assert ('conversations' in result) == (stage == 'markers')
    else:
        with pytest.raises(data_export.ExportReadUnavailable):
            _export_body(False)
    assert attempts == 2


@pytest.mark.parametrize('error', [data_export.MultipartReadExpired, data_export.MultipartPointerReadExpired])
def test_export_stream_keeps_verified_prefix_when_multipart_retry_expires(fake_db, monkeypatch, error):
    def rows(*args, **kwargs):
        yield {'id': 'verified'}
        raise error('internal')

    monkeypatch.setattr(conversations_db, 'iter_all_conversations', rows)
    payload = json.loads(_export_body(True))
    assert payload['conversations'] == [{'id': 'verified'}]
    assert payload['export_error'] == 'temporary_read_failure'
    assert payload['export_complete'] is False
    assert 'memories' not in payload


def test_export_marker_retry_keeps_deletions_observed_before_the_failed_page(fake_db, monkeypatch):
    original = data_export._iter_user_subcollection
    attempts = 0

    def rows(uid, section, *, marker_after=None):
        nonlocal attempts
        if section != 'deleted_conversations':
            yield from original(uid, section)
            return
        attempts += 1
        if attempts == 1:
            yield {'id': 'removed'}
            raise TimeoutError

    monkeypatch.setattr(data_export, '_iter_user_subcollection', rows)
    rows_with_evidence = [
        {
            'id': f'mem-{source}',
            'content': f'memory from {source}',
            'evidence': [dict(MEMORY_EVIDENCE[0], source_id=source)],
            'category': 'interesting',
            'visibility': 'private',
            'created_at': NOW,
            'updated_at': NOW,
        }
        for source in ('live', 'removed')
    ]
    _install_memory_history(monkeypatch, rows_with_evidence)
    payload = json.loads(_export_body(True))
    assert attempts == 2
    assert [row['id'] for row in payload['memories']] == ['mem-live']
    assert payload['export_complete'] is True


def _exported(payload: Dict[str, Any], path: str) -> List[Dict[str, Any]]:
    entry = registry.USER_COLLECTIONS[path]
    key = entry.key or path
    return payload.get(key, []) if entry.section == 'top' else payload[entry.section][key]


# Spelled out here, so that changing a rule in the registry has to be meant.
LEFT_OUT = [
    'frame_vision_receipts',
    'conversation_keyframe_jobs',
    'memory_review_queue',
    'memory_corrections',
    'memory_operations',
    'memory_commits',
    'memory_source_replacements',
    'memory_evidence',
    'task_recurrence_inbox',
    'chat_first_proactive_intents',
    'chat_first_dead_letters',
    'chat_first_deferrals',
    'daily_memory_sweep_sources',
    'daily_memory_sweep_daily_summary_staged',
    'daily_memory_sweep_onboarding_staged',
    'daily_memory_sweep_model_invocations',
]
STILL_SHOWN = [
    'candidates',
    'goals',
    'workstreams',
    'staged_tasks',
    'task_interventions',
    'goals/events',
    'workstreams/events',
    'workstreams/artifact_refs',
    'workstreams/continuation_checkpoints',
]


def test_every_deletion_rule_is_the_one_meant():
    rules = {
        path: entry.deleted
        for path, entry in registry.USER_COLLECTIONS.items()
        if isinstance(entry, registry.Export) and entry.deleted
    }
    assert rules == {
        **dict.fromkeys(LEFT_OUT, 'out'),
        **dict.fromkeys(STILL_SHOWN, 'unlink'),
        **dict.fromkeys(['memory_items', 'memory_historical_overrides'], 'memory'),
        **dict.fromkeys(['memory_graph_assertions', 'dream_vocabulary'], 'prove'),
    }


@pytest.mark.parametrize('stream', ['true', 'false'])
@pytest.mark.parametrize('path', [*LEFT_OUT, *STILL_SHOWN])
def test_export_route_follows_the_app_for_rows_made_from_a_conversation(fake_db, monkeypatch, stream, path):
    _seed_sources(fake_db, monkeypatch)
    rows = [
        {
            'id': f'row-{source}',
            'title': f'text of {source}',
            'made_from': f'conversation:{source}:item:1',
            'evidence_refs': [{'kind': 'conversation', 'id': source, 'quote': f'quote from {source}'}],
        }
        for source in SOURCES
    ] + [{'id': 'row-own', 'title': 'typed by hand'}]
    parent, _, child = path.partition('/')
    if child:
        fake_db.collections[parent] = [{'id': 'parent'}]
        fake_db.nested[('parent', child)] = [_Doc(row, row['id'], '', fake_db) for row in rows]
    else:
        fake_db.collections[path] = rows

    payload, text = _get_export(stream)

    exported = {row['id']: row for row in _exported(payload, path)}
    kept = {'own', *STAYS} if path in LEFT_OUT else {'own', *SOURCES}
    assert set(exported) == {f'row-{source}' for source in kept}
    assert {row['title'] for row in exported.values()} == {
        'typed by hand' if source == 'own' else f'text of {source}' for source in kept
    }
    for source in GONE:
        assert f'conversation:{source}:' not in text
    for source in [*GONE, *CUT]:
        assert f'quote from {source}' not in text
    assert {source: exported[f'row-{source}'].get('$source_hidden') for source in STAYS} == STAYS
    assert '$source_hidden' not in exported['row-own']
    for source in STAYS.keys() - set(CUT):
        assert exported[f'row-{source}']['evidence_refs'] == rows[SOURCES.index(source)]['evidence_refs']
    assert 'erased line' not in text


@pytest.mark.parametrize('stream', ['true', 'false'])
def test_export_route_leaves_out_everything_that_repeats_a_memory_of_a_deleted_conversation(
    fake_db, monkeypatch, stream
):
    _seed_sources(fake_db, monkeypatch)

    def memory(source: str) -> Dict[str, Any]:
        quote = {'quote': f'quote from {source}'}
        evidence = {**MEMORY_EVIDENCE[0], 'evidence_id': f'ev-{source}', 'source_id': source, 'quote_refs': [quote]}
        return {
            'id': f'mem-{source}',
            'content': f'memory from {source}',
            'evidence': [evidence],
            'category': 'interesting',
            'visibility': 'private',
            'created_at': NOW,
            'updated_at': NOW,
        }

    edited = {**memory('live'), 'id': 'mem-edited', 'content': 'corrected by hand'}
    edited['evidence'] = [{**MEMORY_EVIDENCE[0], 'source_type': 'memory', 'source_id': 'mem-removed'}]
    _install_memory_history(monkeypatch, [*map(memory, SOURCES), edited])
    named = [*SOURCES, 'edited', 'forgotten', 'replaced', 'old']
    fake_db.collections['memory_items'] = [
        *(
            {'id': f'mem-{s}', 'content': f'memory from {s}', 'evidence': memory(s)['evidence']}
            for s in SOURCES
            if s != 'purged'
        ),
        # 'mem-purged' is known only from the exported memories.
        {'id': 'mem-edited', 'content': 'corrected by hand', 'supersedes': ['mem-removed']},
        {'id': 'mem-forgotten', 'status': 'tombstoned'},  # its history still waits for cleanup
        # Neither is among the exported memories.
        {'id': 'mem-replaced', 'status': 'superseded', 'evidence': memory('removed')['evidence']},
    ]
    fake_db.collections['memory_historical_overrides'] = [{'id': 'mem-old', 'status': 'tombstoned'}]
    fake_db.collections['memory_evidence'] = [
        {'id': f'ev-{s}', 'conversation_id': s, 'quote_refs': [{'quote': f'quote from {s}'}]} for s in SOURCES
    ]
    repeats = ('memory_operations', 'memory_review_queue', 'memory_corrections', 'memory_graph_assertions')
    for path in repeats:
        fake_db.collections[path] = [
            {'id': f'{path}-{s}', 'memory_id': f'mem-{s}', 'text': f'memory from {s}'} for s in named
        ]

    payload, text = _get_export(stream)

    memories = {row['id']: row for row in payload['memories']}
    assert set(memories) == {'mem-edited', *(f'mem-{source}' for source in STAYS)}
    assert {source: memories[f'mem-{source}'].get('$source_hidden') for source in STAYS} == STAYS
    assert set(memories) == {row['id'] for row in _exported(payload, 'memory_items')}
    for path in repeats:
        # A derived relationship also needs every word behind its memory to be in the file.
        kept = {'edited', *(WHOLE if path == 'memory_graph_assertions' else STAYS)}
        assert {row['id'] for row in _exported(payload, path)} == {f'{path}-{source}' for source in kept}
    evidence = {row['conversation_id']: 'quote_refs' in row for row in _exported(payload, 'memory_evidence')}
    assert evidence == {source: source not in CUT for source in STAYS}
    for source in [*GONE, 'forgotten', 'replaced', 'old']:
        assert f'memory from {source}' not in text
    for source in [*GONE, *CUT]:
        assert f'quote from {source}' not in text
    assert 'quote from live' in text


@pytest.mark.parametrize('stream', ['true', 'false'])
def test_export_route_keeps_what_the_app_still_shows_without_the_deleted_source(fake_db, monkeypatch, stream):
    _seed_sources(fake_db, monkeypatch)
    blocks = [
        {'type': 'conversationLink', 'conversation_id': source, 'summary': f'summary of {source}'} for source in SOURCES
    ]
    # What the assistant read is saved as text, cut before the id of its source. An agent's answer is shown in the app.
    steps = [
        {'type': 'toolCall', 'name': 'search', 'output': 'Heard: "words said"... (truncated)'},
        {'type': 'thinking', 'text': 'They heard "words said"'},
        {'type': 'agentCompletion', 'title': 'Look it up', 'output': 'Found conversations/removed'},
    ]
    cited = {'type': 'citation', 'kind': 'conversation', 'sourceId': 'removed'}
    title, preview = {'title': ' summary of removed '}, {'preview': 'summary of removed, cited'}
    # An answer can name its source in its own words. That is not a line the app made.
    live = {**cited, 'sourceId': 'live', 'title': 'Weekly planning', 'preview': 'What to build'}
    named = 'Found it\nSource - Weekly planning'
    receipt = {'type': 'editReceipt', 'targetId': 'removed', 'summary': 'Renamed it'}
    fake_db.collections['messages'] = [
        {
            'id': 'message',
            'text': 'the answer',
            'created_at': NOW,
            'memories_id': list(SOURCES),
            # Text a person typed is not a link, even when it looks like one.
            'typed': ['see conversations/removed', 'https://h.omi.me/conversations/removed', '{"a":1}'],
            'content_blocks': steps,
            'metadata': ' ' + json.dumps({'content_blocks': [*blocks, receipt], 'origin': 'app'}),
            'chart_data': '{"ref":"conversations/removed#line-1","note":"keep"}',
        },
        {
            'id': 'searched',
            'text': named,
            'created_at': NOW,
            'metadata': json.dumps({'content_blocks': [*steps, live]}),
        },
        # The Mac app writes the text of an answer that has none, a line for each block.
        *(
            {'id': 'without-text', 'text': line, 'created_at': NOW, 'content_blocks': [block]}
            for block, line in [
                (steps[0], f"Goal - Run\nTool - search - {steps[0]['output']}\nTask"),
                # The app cuts a long text.
                ({**steps[1], 'text': 'They heard it. ' * 20}, 'Thinking - ' + 'They heard it. ' * 10),
                (blocks[0], f"Meeting notes ready - {blocks[0]['summary']}"),
                ({**blocks[0], 'type': 'captureLink'}, f"Capture - {blocks[0]['summary']}"),
                ({**cited, **title, **preview}, 'Source - summary of removed - summary of removed, cited'),
                ({**cited, **title, 'preview': 'summary of removed'}, 'Source - summary of removed'),
                ({**cited, **preview}, 'Source - summary of removed, cited'),
            ]
        ),
    ]
    fake_db.collections['chat_sessions'] = [{'id': 'session', 'title': 'Today', 'preview': 'Tool - search - Heard'}]
    tasks = [
        {'id': f'task-{source}', 'description': f'task from {source}', 'conversation_id': source} for source in SOURCES
    ]
    linked = {'id': 'task-linked', 'description': 'accepted by hand'}
    links = [{'kind': 'conversation', 'id': source} for source in ('removed', 'partial')]
    rows = [*tasks, {**linked, 'provenance': links}, {'id': 'task-odd', 'conversation_id': ['removed']}]
    monkeypatch.setattr(data_export, 'iter_all_action_items', lambda _uid: iter(rows))

    def person(source: str, *earlier: str, pool: str = '') -> Dict[str, Any]:
        heard = [*earlier, source]
        voices = [{'transcript': f'voice from {s}', 'source': {'conversation_id': s}} for s in heard]
        return {
            'id': f'person-{source}',
            'name': f'friend {source}',
            'speech_samples': [f'{s}.wav' for s in heard],
            'speech_sample_transcripts': [f'voice from {s}' for s in heard],
            'speech_sample_source': {'conversation_id': source},
            **({pool: voices if pool == 'person_voice_confirmations' else voices[0]} if earlier else {}),
        }

    people = [
        *map(person, ['live', 'partial', 'removed', 'cut']),
        person('merged', 'purged', pool='person_voice_confirmations'),
        person('unmerged', 'purged', pool='person_voice_base'),
    ]
    monkeypatch.setattr(data_export, 'get_people', MagicMock(return_value=people))

    payload, text = _get_export(stream)

    assert payload['other_data']['chat_sessions'] == [{'id': 'session', 'title': 'Today'}]
    message, searched, *without_text = payload['chat_messages']
    metadata = json.loads(message['metadata'])
    assert message['text'] == 'the answer' and metadata['origin'] == 'app'
    assert message['memories_id'] == list(STAYS)
    assert message['typed'] == fake_db.collections['messages'][0]['typed']
    kept = [block['conversation_id'] for block in metadata['content_blocks'] if block['type'] == 'conversationLink']
    assert kept == [source for source in STAYS if source not in CUT]
    # What the assistant did stays in the chat, as in the app.
    assert metadata['content_blocks'][-1] == {'type': 'editReceipt', 'summary': 'Renamed it'}
    shown = [{'type': 'toolCall', 'name': 'search'}, {'type': 'thinking'}, steps[2]]
    assert message['content_blocks'] == shown
    assert json.loads(message['chart_data']) == {'note': 'keep'}
    assert searched['text'] == named and json.loads(searched['metadata']) == {'content_blocks': [*shown, live]}
    assert [('text' in row, row['content_blocks']) for row in without_text] == [
        (False, shown[:1]),
        (False, shown[1:2]),
        *[(False, [])] * 5,
    ]
    assert 'words said' not in text.replace(steps[2]['output'], '')
    exported = {row['id']: row for row in payload['action_items']}
    assert set(exported) == {'task-linked', *(f'task-{source}' for source in STAYS)} | {'task-odd'}
    assert exported['task-linked'] == {**linked, 'provenance': links[1:], '$source_hidden': True}
    assert payload['people'][:2] == [people[0], {**people[1], '$source_hidden': True}]
    names = [
        {'id': f'person-{source}', 'name': f'friend {source}'} for source in ('removed', 'cut', 'merged', 'unmerged')
    ]
    names[1]['$source_hidden'] = True
    assert payload['people'][2:] == names
    for source in GONE:
        assert f'summary of {source}' not in text


@pytest.mark.parametrize('stream', ['true', 'false'])
@pytest.mark.parametrize('deleted', [True, False])
def test_saved_tool_results_stay_until_a_conversation_is_deleted(fake_db, monkeypatch, stream, deleted):
    monkeypatch.setattr(data_export, '_list_user_collections', lambda uid: list(fake_db.collections))
    blocks = [{'type': 'toolCall', 'name': 'search', 'output': 'a memory'}, {'type': 'thinking', 'text': 'a memory'}]
    hidden = {'id': 'concealed', 'hidden': True, 'created_at': NOW, 'started_at': NOW, 'transcript_segments': SEGMENTS}
    fake_db.collections['conversations'] = [hidden]
    written = {'text': 'Tool - search - a memory', 'metadata': '{"about":"conversations/concealed"}'}
    fake_db.collections['messages'] = [{'id': 'message', 'created_at': NOW, 'content_blocks': blocks, **written}]
    # A deleted memory leaves no lasting record, so it does not count.
    fake_db.collections['memory_items'] = [{'id': 'mem', 'status': 'tombstoned'}]
    fake_db.collections['deleted_conversations'] = [{'id': 'purged'}] if deleted else []

    payload, _ = _get_export(stream)

    (message,) = payload['chat_messages']
    shown = [{'type': 'toolCall', 'name': 'search'}, {'type': 'thinking'}]
    assert message['content_blocks'] == (shown if deleted else blocks)
    assert ('text' in message) is not deleted
    # Only its metadata, which is JSON text, names the hidden conversation.
    assert message['$source_hidden'] is True


@pytest.mark.parametrize('stream', ['true', 'false'])
def test_export_route_judges_corrections_and_learned_words_by_every_source(fake_db, monkeypatch, stream):
    _seed_sources(fake_db, monkeypatch)
    fake_db.collections['transcript_corrections'] = [
        {'id': source, 'edits': [{'before': f'words of {source}'}]} for source in SOURCES
    ]
    fake_db.collections['review_do_not_redo'] = [
        {'id': 'opaque-key', 'created_at': 'today'},
        *(
            {'id': f'key-{source}', 'path': f'conversations/{source}', 'before': f'words of {source}'}
            for source in GONE
        ),
    ]
    monkeypatch.setattr(data_export, 'get_people', MagicMock(return_value=[{'id': 'friend', 'name': 'Sam'}]))
    linked = [{'kind': 'conversation', 'id': 'removed'}]
    tasks = [{'id': 'todo'}, {'id': 'linked', 'provenance': linked}]
    monkeypatch.setattr(data_export, 'iter_all_action_items', lambda _uid: iter(tasks))
    terms = {
        **{f'term of {source}': [f'conversations/{source}#line-1'] for source in SOURCES},
        'term of records': ['people/friend', 'action_items/todo', 'conversations/live#line-1'],
        'term of a linked task': ['action_items/linked'],
        'term of both': ['conversations/live#line-1', 'conversations/removed#line-1'],
        'term of nothing': [],
        'odd term': 5,
    }
    fake_db.collections['dream_vocabulary'] = [
        {'id': 'words', 'source': [5, *({'term': term, 'evidence': evidence} for term, evidence in terms.items())]},
        {'id': 'odd', 'source': 5},
    ]

    payload, text = _get_export(stream)

    other = payload['other_data']
    assert [row['id'] for row in other['transcript_corrections']] == ['live', 'unmerged']
    assert [row['id'] for row in other['review_do_not_redo']] == ['opaque-key']
    words, odd = other['dream_vocabulary']
    assert {item['term'] for item in words['source']} == {'term of records', *(f'term of {source}' for source in WHOLE)}
    assert odd == {'id': 'odd', 'source': []}
    assert 'words of removed' not in text


@pytest.mark.parametrize('stream', ['true', 'false'])
def test_one_damaged_field_does_not_deny_the_export(fake_db, monkeypatch, stream):
    _seed_sources(fake_db, monkeypatch)
    deep, unreadable = ('{"a":' * depth + '"conversations/removed"' + '}' * depth for depth in (900, 100_000))
    fake_db.collections['messages'] = [
        {'id': 'deep', 'text': 'hello', 'created_at': NOW, 'metadata': deep},
        {'id': 'next', 'text': 'still here', 'created_at': NOW, 'metadata': unreadable},
        {
            'id': 'odd',
            'created_at': NOW,
            'metadata': '{not json',
            'content_blocks': [{'type': ['odd'], 'text': 'kept'}],
        },
    ]

    payload, _ = _get_export(stream)

    first = payload['chat_messages'][0]
    assert first['text'] == 'hello' and first['$undecodable'] is True and 'metadata' not in first
    assert payload['chat_messages'][1]['text'] == 'still here'
    odd = payload['chat_messages'][2]
    assert odd['metadata'] == '{not json' and odd['content_blocks'][0]['text'] == 'kept'


@pytest.mark.parametrize('stream', ['true', 'false'])
def test_a_deletion_still_running_already_takes_its_quotes_out(fake_db, monkeypatch, stream):
    _seed_sources(fake_db, monkeypatch)
    shared = next(row for row in fake_db.collections['conversations'] if row['id'] == 'shared')
    # The marker comes first. The recording gives up the claim and names the deleted part later.
    del shared['deleted_spans']
    shared['claims'].append({'conversation_id': 'purged'})
    damaged = [{'claims': 5}, {'claims': [5, {'conversation_id': 5}]}, {'recording': None, 'v3_recording_ids': 5}]
    fake_db.collections['conversations'] += [{**shared, 'id': f'damaged-{n}', **row} for n, row in enumerate(damaged)]
    rows = [{'id': source, 'note': {'conversation_id': source, 'quote': f'quote from {source}'}} for source in SOURCES]
    fake_db.collections['goals'] = rows

    payload, text = _get_export(stream, complete=False)

    assert 'quote from beside' not in text
    assert 'quote from partial' in text
    assert len(_exported(payload, 'goals')) == len(rows)
