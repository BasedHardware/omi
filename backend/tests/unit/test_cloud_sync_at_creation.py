"""A conversation made from words a phone or Mac transcribed stores its account's cloud sync setting."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from config.batch_pipeline import record_capture_eligible
import database.users as users_db
import routers.developer as developer
from models.conversation import Conversation
from utils.sync import held_local_replay as replay

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
SEGMENT = {'text': 'hello world', 'speaker': 'SPEAKER_00', 'speaker_id': 0, 'is_user': True, 'start': 0.0, 'end': 1.5}


@pytest.fixture(params=[(True, True), (False, False), ('unreadable', False)], ids=['on', 'off', 'unreadable'])
def stored(request, monkeypatch):
    """What the account's setting must be stored as."""
    setting, expected = request.param

    def read(uid):
        if setting == 'unreadable':
            raise TimeoutError
        return setting

    monkeypatch.setattr(users_db, 'get_user_private_cloud_sync_enabled', read)
    return expected


@pytest.mark.parametrize('session', [None, 'client-session'])
def test_an_upload_of_words(monkeypatch, stored, session):
    made = []

    def process(uid, language, conversation, **_):
        made.append(conversation)
        return Conversation(
            id=getattr(conversation, 'id', 'made'),
            created_at=NOW,
            started_at=NOW,
            finished_at=NOW,
            source=conversation.source,
            structured={'title': 'Design review'},
            transcript_segments=conversation.transcript_segments,
            private_cloud_sync_enabled=conversation.private_cloud_sync_enabled,
            status='completed',
        )

    saved = []
    monkeypatch.setattr(developer, 'process_conversation', process)
    monkeypatch.setattr(developer, 'resolve_geolocation', lambda value: value)
    monkeypatch.setattr(developer.conversation_tombstones, 'is_deleted', lambda *_: False)
    monkeypatch.setattr(developer.conversations_db, 'get_conversation', lambda *_, **__: None)
    monkeypatch.setattr(
        developer.lifecycle_service,
        'create_processing_conversation',
        lambda uid, payload, **_: saved.append(payload) or True,
    )
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', lambda *_, **__: None)
    request = developer.CreateConversationFromTranscriptRequest.model_validate(
        {
            'transcript_segments': [SEGMENT],
            'source': 'desktop',
            'started_at': NOW,
            'finished_at': NOW.replace(second=2),
            'client_session_id': session,
        }
    )
    developer._create_conversation_from_segments('uid1', request)
    assert made[0].private_cloud_sync_enabled is stored
    assert [row['private_cloud_sync_enabled'] for row in saved] == ([stored] if session else [])
    # Batch transcription waits for a recording. Words arrive without one, whatever the setting says.
    policy = SimpleNamespace(live_record_enabled=True)
    row = {'external_data': made[0].external_data, 'language': 'en', 'private_cloud_sync_enabled': True}
    assert not record_capture_eligible('uid1', row, policy=policy)
    assert record_capture_eligible('uid1', {**row, 'external_data': None}, policy=policy)


def test_a_replay_of_held_words(monkeypatch, stored):
    saved = []
    monkeypatch.setattr(replay.conversations_db, 'get_conversation_raw_snapshot', lambda *_, **__: None)
    monkeypatch.setattr(replay.conversation_tombstones, 'is_deleted', lambda *_: False)
    monkeypatch.setattr(
        replay.conversation_lifecycle, 'create_completed_conversation', lambda uid, row, **_: saved.append(row) or True
    )
    replay.default_persist_create(
        'uid1', 'client-session', [SEGMENT], ('unit',), language='en', started_at=NOW, finished_at=NOW
    )
    assert saved[0]['private_cloud_sync_enabled'] is stored
