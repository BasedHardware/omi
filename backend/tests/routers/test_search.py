"""Global-search overview tile counts.

Hermetic: every Firestore read is patched at the router's module references or
served by a MagicMock client injected into the database helpers.
"""

import time
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import database.conversations as conversations_db
import database.memories as memories_db
import database.users as users_db
from database.ports.folders import FolderEntity
from routers import search as search_router


def _client(router_module) -> TestClient:
    app = FastAPI()
    app.include_router(router_module.router)
    app.dependency_overrides[router_module.auth.get_current_user_uid] = lambda: 'uid1'
    return TestClient(app)


# --- overview counts ------------------------------------------------------

FOLDERS = [
    FolderEntity(id='f-work', name='Work', icon='💼', color='#3B82F6', order=0),
    FolderEntity(id='f-personal', name='Personal', icon='👤', color='#10B981', order=1),
    FolderEntity.model_construct(id=None, name='Broken'),
]


def _patch_overview(**overrides):
    def conversations_count(uid, *, starred=None, folder_id=None):
        assert uid == 'uid1'
        if starred:
            return 4
        return {'f-work': 7, 'f-personal': 2}[folder_id]

    fakes = {
        'get_folders': MagicMock(return_value=FOLDERS),
        'get_conversations_count': MagicMock(side_effect=conversations_count),
        'get_summaries_count': MagicMock(return_value=30),
        'count_default_visible_memories': MagicMock(return_value=120),
        'count_people': MagicMock(return_value=5),
        'count_conversations_with_geolocation': MagicMock(return_value=11),
    }
    fakes.update(overrides)
    return fakes, [
        patch.object(search_router.folders_db, 'get_folders', fakes['get_folders']),
        patch.object(search_router.conversations_db, 'get_conversations_count', fakes['get_conversations_count']),
        patch.object(search_router.daily_summaries_db, 'get_summaries_count', fakes['get_summaries_count']),
        patch.object(
            search_router.memories_db, 'count_default_visible_memories', fakes['count_default_visible_memories']
        ),
        patch.object(search_router.users_db, 'count_people', fakes['count_people']),
        patch.object(
            search_router.conversations_db,
            'count_conversations_with_geolocation',
            fakes['count_conversations_with_geolocation'],
        ),
    ]


def _get_overview(patches, client=None):
    for p in patches:
        p.start()
    try:
        return (client or _client(search_router)).get('/v1/search/overview')
    finally:
        for p in patches:
            p.stop()


def test_overview_shape_and_counts():
    fakes, patches = _patch_overview()
    response = _get_overview(patches)

    assert response.status_code == 200
    assert response.json() == {
        'starred': 4,
        'folders': [
            {'id': 'f-work', 'name': 'Work', 'icon': '💼', 'color': '#3B82F6', 'count': 7},
            {'id': 'f-personal', 'name': 'Personal', 'icon': '👤', 'color': '#10B981', 'count': 2},
        ],
        'recaps': 30,
        'memories': 120,
        'people': 5,
        'places': 11,
    }
    fakes['get_summaries_count'].assert_called_once_with('uid1')
    fakes['count_people'].assert_called_once_with('uid1')


def test_one_failing_count_does_not_fail_the_others():
    def conversations_count(uid, *, starred=None, folder_id=None):
        if folder_id == 'f-work':
            raise RuntimeError('boom')
        return 4 if starred else 2

    fakes, patches = _patch_overview(
        count_default_visible_memories=MagicMock(side_effect=RuntimeError('aggregation unavailable')),
        get_conversations_count=MagicMock(side_effect=conversations_count),
    )
    response = _get_overview(patches)

    assert response.status_code == 200
    body = response.json()
    # A failed count is null, never a false 0: the app then shows the tile without a number.
    assert body['memories'] is None
    assert body['starred'] == 4
    assert body['people'] == 5
    assert body['places'] == 11
    assert body['recaps'] == 30
    assert [(f['id'], f['count']) for f in body['folders']] == [('f-work', None), ('f-personal', 2)]


def test_slow_count_degrades_at_remaining_request_budget(monkeypatch):
    monkeypatch.setenv('HTTP_GET_TIMEOUT', '30')
    monkeypatch.delenv('OMI_LIST_READ_BUDGET_SECONDS', raising=False)
    release_count = Event()

    def slow_count(uid):
        release_count.wait(timeout=5)
        return 120

    def authenticate(request: Request):
        # Simulate time already spent before the route runs, leaving about 1.5 s: enough for the fast counts on a busy runner.
        request.state.omi_request_started_monotonic = time.monotonic() - 22.5
        return 'uid1'

    _, patches = _patch_overview(count_default_visible_memories=MagicMock(side_effect=slow_count))
    client = _client(search_router)
    client.app.dependency_overrides[search_router.auth.get_current_user_uid] = authenticate
    try:
        with patch.object(search_router, 'record_fallback') as record_fallback:
            response = _get_overview(patches, client=client)
    finally:
        release_count.set()

    assert response.status_code == 200
    body = response.json()
    assert body['memories'] is None
    assert body['starred'] == 4
    assert [folder['count'] for folder in body['folders']] == [7, 2]
    record_fallback.assert_called_once_with(
        component='firestore_read', from_mode='count', to_mode='none', reason='timeout', outcome='degraded'
    )


def test_folder_read_failure_returns_empty_folders_and_other_counts():
    fakes, patches = _patch_overview(get_folders=MagicMock(side_effect=RuntimeError('folders down')))
    response = _get_overview(patches)

    assert response.status_code == 200
    assert response.json()['folders'] == []
    assert response.json()['starred'] == 4


# --- database count helpers -----------------------------------------------


def _aggregation(value):
    row = MagicMock()
    row.value = value
    return [[row]]


def test_count_people_uses_server_side_aggregation():
    client = MagicMock()
    people_ref = client.collection.return_value.document.return_value.collection.return_value
    people_ref.count.return_value.get.return_value = _aggregation(3)
    people_ref.where.return_value.count.return_value.get.return_value = _aggregation(1)

    assert users_db.count_people('uid1', firestore_client=client) == 2
    client.collection.return_value.document.return_value.collection.assert_called_once_with('people')
    dismissed_filter = people_ref.where.call_args.kwargs['filter']
    assert (dismissed_filter.field_path, dismissed_filter.op_string, dismissed_filter.value) == (
        'is_dismissed',
        '==',
        True,
    )
    people_ref.stream.assert_not_called()


def _row(doc_id, data):
    return SimpleNamespace(id=doc_id, to_dict=lambda: data)


def test_count_conversations_with_geolocation_filters_on_latitude():
    client = MagicMock()
    conversations_ref = client.collection.return_value.document.return_value.collection.return_value
    located = conversations_ref.where.return_value
    located.count.return_value.get.return_value = _aggregation(9)
    # Hidden recordings carry the same geolocation as the conversations over them: never counted twice.
    located.where.return_value.count.return_value.get.return_value = _aggregation(2)
    # Both pre-pairing marks: one row carries both, one has no place, one is a recording counted above.
    place = {'geolocation': {'latitude': 1.25}}
    located.select.return_value.stream.side_effect = [
        [_row('a', place), _row('b', {}), _row('c', {**place, 'recording': True})],
        [_row('a', place), _row('d', place)],
    ]

    assert conversations_db.count_conversations_with_geolocation('uid1', firestore_client=client) == 5
    recording_filter = located.where.call_args.kwargs['filter']
    assert (recording_filter.field_path, recording_filter.op_string, recording_filter.value) == (
        'recording',
        '==',
        True,
    )
    field_filter, *marks = [call.kwargs['filter'] for call in conversations_ref.where.call_args_list]
    assert [(mark.field_path, mark.value) for mark in marks] == [
        ('pre_pairing_quarantined', True),
        ('home_hidden_reason', 'pre_account_untrusted_capture'),
    ]
    assert field_filter.field_path == 'geolocation.latitude'
    # The client rewrites `!= None` into Firestore's unary IS_NOT_NULL filter.
    assert getattr(field_filter.op_string, 'name', field_filter.op_string) == 'IS_NOT_NULL'


def test_count_default_visible_memories_prefers_active_canonical_items():
    client = MagicMock()
    canonical = MagicMock()
    canonical.where.return_value.count.return_value.get.return_value = _aggregation(42)
    client.collection.side_effect = lambda path: canonical if path == 'users/uid1/memory_items' else MagicMock()

    assert memories_db.count_default_visible_memories('uid1', firestore_client=client) == 42
    field_filter = canonical.where.call_args.kwargs['filter']
    assert (field_filter.field_path, field_filter.op_string, field_filter.value) == ('status', '==', 'active')


def test_count_default_visible_memories_falls_back_to_legacy_store():
    client = MagicMock()
    canonical = MagicMock()
    canonical.where.return_value.count.return_value.get.return_value = _aggregation(0)
    users = MagicMock()
    legacy = users.document.return_value.collection.return_value
    legacy.count.return_value.get.return_value = _aggregation(17)
    client.collection.side_effect = lambda path: canonical if path == 'users/uid1/memory_items' else users

    assert memories_db.count_default_visible_memories('uid1', firestore_client=client) == 17
    users.document.assert_called_once_with('uid1')
    users.document.return_value.collection.assert_called_once_with('memories')
