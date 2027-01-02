"""User settings writes touch only the submitted fields and survive a missing user doc."""

from copy import deepcopy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound

from database import desktop_update_channels
from database import users as users_db
from routers import users as users_router

UID = 'uid-settings'


def _merge(target, source):
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = deepcopy(value)


class _Snapshot:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return deepcopy(self._data)


class _UserStore:
    """One ``users/{uid}`` doc with Firestore's dotted-path ``update`` semantics."""

    def __init__(self, row=None):
        self.row = deepcopy(row)
        self.updates = []

    def collection(self, name):
        return self

    def document(self, uid):
        return self

    def get(self, field_paths=None):
        return _Snapshot(self.row)

    def update(self, fields):
        if self.row is None:
            raise NotFound('no user doc')
        self.updates.append(fields)
        for path, value in fields.items():
            *parents, leaf = path.split('.')
            target = self.row
            for part in parents:
                if not isinstance(target.get(part), dict):
                    target[part] = {}
                target = target[part]
            if value is users_db.firestore.DELETE_FIELD:
                target.pop(leaf, None)
            else:
                target[leaf] = value


@pytest.fixture
def store(monkeypatch):
    store = _UserStore({})

    def merge_user_row(uid, fields, *, client):
        assert uid == UID and client is store
        store.row = store.row or {}
        _merge(store.row, fields)

    monkeypatch.setattr(users_db, 'db', store)
    monkeypatch.setattr(users_db, 'get_data_plane_firestore_client', lambda: store)
    monkeypatch.setattr(users_db, 'merge_user_row', merge_user_row)
    monkeypatch.setattr(users_db, 'invalidate', lambda *a: None)
    monkeypatch.setattr(users_db, 'legacy_projection_enabled', lambda: False)
    return store


def test_assistant_settings_keep_sibling_fields_and_sections(store):
    store.row = {'assistant_settings': {'focus': {'enabled': True, 'cooldown_interval': 30}, 'task': {'enabled': True}}}
    submitted = {'focus': {'enabled': False}, 'task': {}, 'update_channel': 'beta'}

    result = users_db.update_assistant_settings(UID, submitted)

    assert store.updates == [{'assistant_settings.focus.enabled': False, 'update_channel': 'beta'}]
    assert result == {
        'focus': {'enabled': False, 'cooldown_interval': 30},
        'task': {'enabled': True},
        'update_channel': 'beta',
    }
    assert submitted['update_channel'] == 'beta'


def test_assistant_settings_empty_patch_writes_nothing(store):
    users_db.update_assistant_settings(UID, {})
    assert store.updates == []


def test_assistant_settings_null_section_does_not_overwrite_map(store):
    store.row = {'assistant_settings': {'focus': {'enabled': True, 'cooldown_interval': 30}}}
    result = users_db.update_assistant_settings(UID, {'focus': None})
    assert store.updates == []
    assert result == {'focus': {'enabled': True, 'cooldown_interval': 30}}


def test_invalid_update_channel_is_rejected_before_any_write(store):
    with pytest.raises(users_db.InvalidUpdateChannelError):
        users_db.update_assistant_settings(UID, {'focus': {'enabled': False}, 'update_channel': 'nightly'})
    assert store.updates == []

    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: UID
    with TestClient(app) as client:
        response = client.patch('/v1/users/assistant-settings', json={'update_channel': 'nightly'})
    assert response.status_code == 400
    assert store.updates == []


def test_assistant_settings_non_channel_value_error_is_not_400(monkeypatch):
    def _boom(_uid, _settings):
        raise ValueError('failed to commit transaction')

    monkeypatch.setattr(users_router.users_db, 'update_assistant_settings', _boom)
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: UID
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.patch('/v1/users/assistant-settings', json={'focus': {'enabled': True}})
    assert response.status_code == 500


def test_update_channels_match_the_release_channels():
    assert users_db._UPDATE_CHANNELS == desktop_update_channels.VALID_CHANNELS


def test_profile_partial_update_keeps_siblings_and_source_memory_ids(store):
    store.row = {'ai_user_profile': {'profile_text': 'old', 'source_memory_ids': ['m1']}}

    result = users_db.update_ai_user_profile(UID, data_sources_used=3)

    assert result == {'profile_text': 'old', 'source_memory_ids': ['m1'], 'data_sources_used': 3}


def test_profile_text_edit_removes_source_memory_ids(store):
    store.row = {'ai_user_profile': {'profile_text': 'old', 'source_memory_ids': ['m1'], 'data_sources_used': 3}}

    result = users_db.update_ai_user_profile(UID, profile_text='new', generated_at='2027-01-01T00:00:00+00:00')

    assert result == {
        'profile_text': 'new',
        'source': 'client',
        'generated_at': '2027-01-01T00:00:00+00:00',
        'data_sources_used': 3,
    }


def test_profile_empty_patch_writes_nothing(store):
    assert users_db.update_ai_user_profile(UID, source='user_edit') == {}
    assert store.updates == []


@pytest.mark.parametrize(
    'write, expected',
    [
        (
            lambda: users_db.set_user_store_recording_permission(UID, True),
            {'store_recording_permission': True},
        ),
        (
            lambda: users_db.set_meeting_note_screenshots_enabled(UID, False),
            {'meeting_note_screenshots_enabled': False},
        ),
        (
            lambda: users_db.update_notification_settings(UID, enabled=False, frequency=2),
            {'notifications_enabled': False, 'notification_frequency': 2},
        ),
        (
            lambda: users_db.set_user_transcription_preferences(UID, single_language_mode=True, vocabulary=['omi']),
            {'transcription_preferences': {'single_language_mode': True, 'vocabulary': ['omi']}},
        ),
        (
            lambda: users_db.set_user_custom_stt_usage(UID, False),
            {'transcription_preferences': {'uses_custom_stt': False, 'custom_stt_since': None}},
        ),
        (
            lambda: users_db.update_assistant_settings(UID, {'focus': {'enabled': True}, 'update_channel': 'stable'}),
            {'assistant_settings': {'focus': {'enabled': True}}, 'update_channel': 'stable'},
        ),
        (
            lambda: users_db.update_ai_user_profile(UID, profile_text='new'),
            {'ai_user_profile': {'profile_text': 'new', 'source': 'client'}},
        ),
    ],
)
def test_missing_user_doc_is_created_with_nested_maps(store, write, expected):
    store.row = None
    write()
    assert store.row == expected


@pytest.mark.parametrize(
    'write, field',
    [
        (lambda: users_db.set_user_speaker_embedding(UID, [0.5]), 'speaker_embedding'),
        (lambda: users_db.set_user_training_data_opt_in(UID, 'approved'), 'training_data_opt_in'),
    ],
)
def test_missing_user_doc_is_created_for_timestamped_writers(store, write, field):
    store.row = None
    write()
    assert field in store.row


def test_existing_doc_uses_dotted_update(store):
    store.row = {'transcription_preferences': {'vocabulary': ['omi']}}
    users_db.set_user_transcription_preferences(UID, single_language_mode=True)
    assert store.updates == [{'transcription_preferences.single_language_mode': True}]
    assert store.row['transcription_preferences'] == {'vocabulary': ['omi'], 'single_language_mode': True}
