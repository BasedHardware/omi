"""GET /v1/search/overview is rate limited and bounds its folder counts and their concurrency."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import folders as folders_db
from database.ports.folders import FolderEntity
from routers import search
from tests.unit.fixtures.counting_rate_limiter import install_counting_limiter


def _folders(count):
    return [FolderEntity.model_construct(id=f'f{n}', name=f'Folder {n}', order=n) for n in range(count)]


@pytest.fixture
def counts(monkeypatch):
    fakes = {}
    for module, name in (
        (search.conversations_db, 'get_conversations_count'),
        (search.conversations_db, 'count_conversations_with_geolocation'),
        (search.daily_summaries_db, 'get_summaries_count'),
        (search.memories_db, 'count_default_visible_memories'),
        (search.users_db, 'count_people'),
    ):
        fakes[name] = Mock(return_value=1)
        monkeypatch.setattr(module, name, fakes[name])
    return fakes


def test_folder_counts_are_capped_and_the_thirty_first_call_is_refused(monkeypatch, counts):
    install_counting_limiter(monkeypatch)
    monkeypatch.setattr(folders_db, 'get_firestore_client', Mock())
    docs = [SimpleNamespace(id=f'f{n}', to_dict=lambda n=n: {'name': f'Folder {n}', 'order': n}) for n in range(120)]
    monkeypatch.setattr(folders_db.FirestoreFolders, '_stream', lambda *a, **k: docs)
    app = FastAPI()
    app.include_router(search.router)
    app.dependency_overrides[search.auth.get_current_user_uid] = lambda: 'uid1'
    client = TestClient(app)

    first = client.get('/v1/search/overview')

    assert len(first.json()['folders']) == 100
    assert counts['get_conversations_count'].call_count == 101  # 100 folders and starred
    statuses = [client.get('/v1/search/overview').status_code for _ in range(30)]
    assert statuses == [200] * 29 + [429]


def _instrument(monkeypatch, count_call):
    state = {'in_flight': 0, 'peak': 0, 'started': 0}

    async def run_blocking(executor, fn, *args, **kwargs):
        if fn is not search._count_or_none:
            return _folders(50)
        state['started'] += 1
        state['in_flight'] += 1
        state['peak'] = max(state['peak'], state['in_flight'])
        try:
            return await count_call()
        finally:
            state['in_flight'] -= 1

    monkeypatch.setattr(search, 'run_blocking', run_blocking)
    return state


async def test_at_most_four_counts_run_at_once(monkeypatch):
    async def quick():
        await asyncio.sleep(0.001)
        return 1

    state = _instrument(monkeypatch, quick)
    monkeypatch.setattr(search, 'list_read_budget_for_request', lambda *a, **k: SimpleNamespace(remaining_seconds=5))

    response = await search.get_search_overview(Mock(), 'uid1')

    assert state['peak'] == 4
    assert state['started'] == 55
    assert [folder.count for folder in response.folders] == [1] * 50


async def test_a_count_still_waiting_for_a_slot_when_the_budget_ends_is_none(monkeypatch):
    async def stuck():
        await asyncio.Event().wait()

    state = _instrument(monkeypatch, stuck)
    monkeypatch.setattr(search, 'list_read_budget_for_request', lambda *a, **k: SimpleNamespace(remaining_seconds=0.05))
    monkeypatch.setattr(search, 'record_fallback', Mock())

    response = await asyncio.wait_for(search.get_search_overview(Mock(), 'uid1'), timeout=0.5)

    assert state['peak'] == 4
    assert response.starred is None
    assert [folder.count for folder in response.folders] == [None] * 50
