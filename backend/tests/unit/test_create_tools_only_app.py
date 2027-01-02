"""An app can be created with chat tools alone: no trigger and no action."""

import io
import json
import os

import pytest
from fastapi import HTTPException, UploadFile

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")
os.environ.setdefault("PINECONE_API_KEY", "test-pinecone-key-not-real")

import routers.apps as apps

MANIFEST = 'https://a.test/.well-known/omi-tools.json'
TOOL = {'name': 'add_note', 'description': 'Add a note', 'endpoint': '/notes'}


@pytest.fixture
def create(monkeypatch):
    saved = []
    monkeypatch.setattr(apps, '_upload_logo', lambda app_id, contents: 'https://a.test/logo.png')
    monkeypatch.setattr(apps, 'add_app_to_db', saved.append)
    monkeypatch.setattr(apps, 'upsert_app_payment_link', lambda *args: None)

    def run(integration, manifest=None):
        monkeypatch.setattr(apps, 'fetch_app_chat_tools_from_manifest', lambda url: manifest)
        data = {
            'name': 'Notes',
            'description': 'Takes notes',
            'category': 'other',
            'author': 'Ada',
            'private': True,
            'capabilities': ['external_integration'],
            'external_integration': {'app_home_url': 'https://a.test', **integration},
        }
        apps.create_app(json.dumps(data), UploadFile(filename='logo.png', file=io.BytesIO(b'logo')), uid='owner')
        return saved[0]

    run.saved = saved
    return run


@pytest.mark.parametrize('empty', [{}, {'triggers_on': None, 'actions': []}, {'actions': None}])
def test_a_manifest_with_tools_is_enough(create, empty):
    app = create({'chat_tools_manifest_url': MANIFEST, **empty}, {'tools': [dict(TOOL)]})
    assert app['chat_tools'][0]['endpoint'] == 'https://a.test/notes'
    assert app['external_integration']['chat_tools_manifest_url'] == MANIFEST
    assert not app['external_integration'].get('triggers_on')


@pytest.mark.parametrize('manifest', [None, {'tools': []}])
def test_a_manifest_without_tools_is_refused(create, manifest):
    with pytest.raises(HTTPException) as error:
        create({'chat_tools_manifest_url': MANIFEST}, manifest)
    assert error.value.status_code == 422 and error.value.detail.startswith('No usable chat tools')
    assert create.saved == []


@pytest.mark.parametrize('endpoint', ['/notes', 'http-tools/notes', 'https://'])
def test_tools_need_a_full_address(create, endpoint):
    with pytest.raises(HTTPException) as error:
        create({'chat_tools_manifest_url': MANIFEST, 'app_home_url': ''}, {'tools': [{**TOOL, 'endpoint': endpoint}]})
    assert error.value.detail.startswith('No usable chat tools') and create.saved == []


def test_an_address_typed_with_a_capital_is_accepted(create):
    app = create({'chat_tools_manifest_url': MANIFEST, 'app_home_url': 'Https://a.test'}, {'tools': [dict(TOOL)]})
    assert app['chat_tools'][0]['endpoint'] == 'Https://a.test/notes'


@pytest.mark.parametrize('url', [None, ''])
def test_an_integration_that_does_nothing_is_still_refused(create, url):
    with pytest.raises(HTTPException) as error:
        create({'chat_tools_manifest_url': url}, {'tools': [dict(TOOL)]})
    assert error.value.detail.startswith('A trigger, an action or') and create.saved == []


@pytest.mark.parametrize(
    'use',
    [
        {'triggers_on': 'memory_creation', 'webhook_url': 'https://a.test/hook'},
        {'actions': [{'action': 'read_tasks'}]},
    ],
)
def test_a_trigger_or_an_action_still_works_while_the_manifest_is_down(create, use):
    app = create({'chat_tools_manifest_url': MANIFEST, **use})
    assert app['external_integration']['chat_tools_manifest_url'] == MANIFEST and not app.get('chat_tools')
