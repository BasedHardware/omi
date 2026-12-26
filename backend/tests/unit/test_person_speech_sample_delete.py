"""Deleting a voice sample by position, with and without the sample's own file name."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import users as users_db
from routers import users as router_module


@pytest.fixture
def world(monkeypatch):
    stored = [f'u/people_profiles/p1/{name}.wav' for name in ('b', 'c')]
    files = []
    monkeypatch.setattr(router_module, 'get_person', lambda uid, person_id: {'speech_samples': list(stored)})
    monkeypatch.setattr(router_module, 'delete_user_person_speech_sample', lambda *args: files.append(args))
    monkeypatch.setattr(users_db, 'remove_person_speech_sample', lambda uid, person_id, path: stored.remove(path))
    app = FastAPI()
    app.include_router(router_module.router)
    app.dependency_overrides[router_module.auth.get_current_user_uid] = lambda: 'u'
    return TestClient(app), stored, files


@pytest.mark.parametrize('sample_id', ['a.wav', ''])
def test_refuses_when_another_sample_holds_the_position(world, sample_id):
    client, stored, files = world
    response = client.delete('/v1/users/people/p1/speech-samples/0', params={'sample_id': sample_id})
    assert response.status_code == 409
    assert files == []
    assert stored == ['u/people_profiles/p1/b.wav', 'u/people_profiles/p1/c.wav']


@pytest.mark.parametrize('params', [{'sample_id': 'b.wav'}, {}], ids=['matching name', 'released app: position only'])
def test_deletes_the_sample_at_the_position(world, params):
    client, stored, files = world
    response = client.delete('/v1/users/people/p1/speech-samples/0', params=params)
    assert response.status_code == 200
    assert files == [('u', 'p1', 'b.wav')]
    assert stored == ['u/people_profiles/p1/c.wav']
