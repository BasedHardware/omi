"""The export carries every declared collection and names, without its contents, anything it does not know.

Run: firebase emulators:exec --only firestore --project demo-omi \
  "pytest tests/integration/test_data_export_completeness_emulator.py"
"""

from datetime import datetime, timezone
import json
import os
from unittest.mock import MagicMock
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client
from services.users import data_export
from services.users import data_export_registry as registry

pytestmark = pytest.mark.integration

NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)
# Collections read by dedicated readers, which need their own document shapes.
SHAPES = {
    'conversations': {'status': 'completed', 'discarded': False, 'created_at': NOW, 'transcript_segments': []},
    'messages': {'text': 'hello', 'sender': 'human', 'type': 'text', 'created_at': NOW},
    'action_items': {'description': 'task', 'completed': False, 'created_at': NOW, 'updated_at': NOW},
    'people': {'name': 'Sam', 'created_at': NOW, 'updated_at': NOW},
    'conversations/photos': {'base64': 'aGk=', 'created_at': NOW},
    'frame_requests': {'state': 'pruned', 'created_at': NOW},
    'memory_graph_assertions': {'memory_id': 'memory'},
}


@pytest.fixture
def db(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.fail('This proof requires a loopback Firestore emulator')
    client = firestore.Client(project='demo-omi', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    memory = MagicMock(model_dump=MagicMock(return_value={'id': 'memory', 'content': 'a fact'}))
    memories = MagicMock(iter_portability_export_memories=MagicMock(return_value=iter([memory])))
    monkeypatch.setattr(data_export, 'MemoryService', MagicMock(return_value=memories))
    monkeypatch.setattr(data_export, 'export_plugin_user_state', MagicMock(return_value={}))
    yield client
    client.close()


def marker(path: str) -> str:
    return f'seeded-{path.replace("/", "-")}'


def seed(user) -> None:
    for path, entry in registry.USER_COLLECTIONS.items():
        if not isinstance(entry, registry.Export) or path == 'memories':
            continue
        parent, _, child = path.partition('/')
        collection = user.collection(parent)
        if child:
            collection = collection.document(marker(parent)).collection(child)
        # A correction is stored under its conversation's id and exported only while that conversation is whole.
        key = marker('conversations') if entry.speech == 'id' else marker(path)
        collection.document(key).set({**SHAPES.get(path, {}), 'id': key, 'note': marker(path)})


@pytest.mark.parametrize('streaming', [False, True], ids=['spooled', 'streaming'])
def test_every_declared_collection_is_exported_and_unknown_or_token_collections_only_named(db, streaming):
    uid = uuid4().hex
    user = db.collection('users').document(uid)
    user.set({'name': 'Test User'})
    seed(user)
    user.collection('not_declared_yet').document('a').set({'note': 'unknown-contents'})
    user.collection('integrations').document('google_calendar').set({'access_token': 'token-contents'})
    user.collection('goals').document(marker('goals')).collection('not_declared_child').document('a').set(
        {'note': 'unknown-child-contents'}
    )
    # Screen data is not in the export, whether it has its own collection or is a field of another row.
    for collection in (
        user.collection('screen_activity'),
        user.collection('advice'),
        user.collection('focus_sessions'),
        user.collection('conversations').document(marker('conversations')).collection('screen_frames'),
    ):
        collection.document('a').set({'note': 'screen-contents'})
    for name in registry.WITHHELD:
        user.collection(name).document('a').set({'note': 'withheld-contents'})
    user.collection('desktop_daily_usage').document('screen').set(
        {'id': 'screen', 'watching_seconds': 'screen-contents'}
    )
    # Nothing below a conversation the export omits may reach the file.
    deleted = user.collection('conversations').document('deleted-one')
    deleted.set({**SHAPES['conversations'], 'id': 'deleted-one', 'deleted': True})
    for parent in (deleted, user.collection('conversations').document('hard-deleted')):
        parent.collection('prerecorded').document('a').set({'note': 'deleted-segment'})
    user.collection('transcript_corrections').document('deleted-one').set({'note': 'deleted-segment'})
    # Rows made from a conversation whose deletion marker is all that is left of it.
    user.collection('deleted_conversations').document('purged-one').set({'deleted_at': NOW})
    source = {'kind': 'conversation', 'id': 'purged-one', 'quote': 'deleted-segment'}
    for path, entry in registry.USER_COLLECTIONS.items():
        if isinstance(entry, registry.Export) and entry.deleted in ('out', 'memory', 'unlink') and '/' not in path:
            text = f'still-shown-{path}' if entry.deleted == 'unlink' else 'deleted-segment'
            user.collection(path).document('from-purged').set({'text': text, 'evidence_refs': [source]})
    user.collection('phone_numbers').document('damaged').set(
        {'data_protection_level': 'enhanced', 'phone_number': 'damaged-ciphertext'}
    )

    export = data_export.iter_user_data_export_streaming if streaming else data_export.iter_user_data_export
    body = ''.join(export(uid))
    payload = json.loads(body)

    missing = [
        path
        for path, entry in registry.USER_COLLECTIONS.items()
        if isinstance(entry, registry.Export) and path != 'memories' and marker(path) not in body
    ]
    assert not missing
    assert 'deleted-segment' not in body
    assert body.count('still-shown-') == sum(
        entry.deleted == 'unlink' and '/' not in path
        for path, entry in registry.USER_COLLECTIONS.items()
        if isinstance(entry, registry.Export)
    )
    assert 'screen-contents' not in body
    manifest = payload['export_manifest']
    assert manifest['undeclared'] == ['goals/not_declared_child', 'not_declared_yet']
    assert registry.WITHHELD.keys() <= manifest['left_out'].keys()
    # Importing the database layer makes seeding also write projections, which are left out too.
    assert manifest['left_out']['integrations'] == registry.USER_COLLECTIONS['integrations']
    assert {'id': 'damaged', '$undecodable': True} in payload['other_data']['phone_numbers']
    assert body.count('"$undecodable"') == 1
    assert 'damaged-ciphertext' not in body
    for secret in ('token-contents', 'unknown-contents', 'unknown-child-contents', 'withheld-contents'):
        assert secret not in body
