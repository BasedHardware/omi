"""App/persona logo replacement is upload-first, and a null `connected_accounts` never 500s.

Logo: the PATCH routes deleted the stored GCS logo *before* uploading the new one, so a failed
upload left Firestore pointing at a deleted object; the `_temp/apps/{id}.png` staging file was
never removed. Now the upload happens first, the staging file is always unlinked, and the old
logo is deleted only after the DB write and only when its URL differs from the new one.

connected_accounts: a stored `null` made `'omi' not in None` raise TypeError, a missing key made
`persona['connected_accounts']` raise KeyError, and one bad persona aborted the whole migration.

Seam: route functions are called directly with collaborators patched; no HTTP, Firestore or GCS.
"""

import asyncio
import contextlib
import json
import os
from unittest.mock import MagicMock

import pytest

import routers.apps as apps_router
import utils.apps as utils_apps

OLD_LOGO = 'https://storage.googleapis.com/omi-apps/old-logo.png'
NEW_LOGO = 'https://storage.googleapis.com/omi-apps/app-1.png'


class _Upload:
    """Stands in for fastapi UploadFile on both the sync (`.file.read()`) and async (`.read()`) routes."""

    def __init__(self):
        self.file = MagicMock(read=MagicMock(return_value=b'png-bytes'))

    async def read(self):
        return b'png-bytes'


async def _run_blocking(executor, fn, *args, **kwargs):
    return fn(*args, **kwargs)


@pytest.fixture
def staging(tmp_path, monkeypatch):
    """Run in a temp cwd so `_temp/apps` staging is observable and isolated."""
    monkeypatch.chdir(tmp_path)
    return tmp_path / '_temp' / 'apps'


@pytest.fixture
def storage(monkeypatch, staging):
    events = []

    def _upload(path, app_id):
        assert os.path.exists(path), 'logo must be staged before upload'
        assert os.path.dirname(path) == os.path.join('_temp', 'apps') and app_id in os.path.basename(path)
        events.append(('upload', app_id))
        return NEW_LOGO

    monkeypatch.setattr(apps_router, 'upload_app_logo', _upload)
    monkeypatch.setattr(apps_router, 'delete_app_logo', lambda url: events.append(('delete', url)))
    return events


# ---------- app PATCH (sync route) ----------


def _app_patch(monkeypatch, events, stored_image=OLD_LOGO):
    stored = {
        'id': 'app-1',
        'uid': 'owner',
        'name': 'App',
        'category': 'productivity',
        'author': 'A',
        'description': 'D',
        'image': stored_image,
        'capabilities': ['chat'],
        'approved': False,
        'private': True,
    }
    monkeypatch.setattr(apps_router, 'get_available_app_by_id', lambda app_id, uid: dict(stored))
    monkeypatch.setattr(apps_router, 'update_app_in_db', lambda data: events.append(('db', data.get('image'))))
    monkeypatch.setattr(apps_router, 'upsert_app_payment_link', lambda *a, **k: None)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda *a, **k: None)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda *a, **k: None)
    return apps_router.update_app('app-1', app_data=json.dumps({'name': 'App'}), file=_Upload(), uid='owner')


def test_app_patch_upload_failure_keeps_old_logo_and_db_and_cleans_staging(monkeypatch, storage, staging):
    def _boom(path, app_id):
        raise RuntimeError('gcs down')

    monkeypatch.setattr(apps_router, 'upload_app_logo', _boom)
    with pytest.raises(RuntimeError):
        _app_patch(monkeypatch, storage)

    assert storage == []  # no delete of the old logo, no DB write
    assert not list(staging.iterdir())


def test_app_patch_success_deletes_old_logo_only_after_db_write(monkeypatch, storage, staging):
    assert _app_patch(monkeypatch, storage) == {'status': 'ok'}

    assert storage == [('upload', 'app-1'), ('db', NEW_LOGO), ('delete', OLD_LOGO)]
    assert not list(staging.iterdir())


def test_app_patch_same_url_overwrite_does_not_delete_the_new_logo(monkeypatch, storage):
    _app_patch(monkeypatch, storage, stored_image=NEW_LOGO)

    assert ('delete', NEW_LOGO) not in storage


# ---------- persona PATCH (async route) ----------


PERSONA = {
    'id': 'persona-1',
    'uid': 'uid-1',
    'name': 'Ada',
    'username': 'ada',
    'description': 'Mine.',
    'category': 'personality-emulation',
    'capabilities': ['persona'],
    'approved': False,
    'private': True,
    'image': OLD_LOGO,
}


def _persona_patch(monkeypatch, events, payload, stored=None, file=None):
    stored = dict(PERSONA if stored is None else stored)
    monkeypatch.setattr(apps_router, 'run_blocking', _run_blocking)
    monkeypatch.setattr(apps_router, 'get_available_app_by_id', lambda pid, uid: dict(stored))
    monkeypatch.setattr(apps_router, 'save_username', lambda *a: None)
    monkeypatch.setattr(apps_router, 'generate_persona_desc', lambda uid, name: 'generated')
    monkeypatch.setattr(apps_router, 'generated_compute_configured', lambda: False)
    monkeypatch.setattr(apps_router, 'update_app_in_db', lambda data: events.append(('db', data.get('image'))))
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda pid: None)

    async def _prompt(uid, persona):
        events.append(('prompt', persona.get('connected_accounts')))
        return 'prompt'

    monkeypatch.setattr(apps_router, 'generate_persona_prompt', _prompt)
    return asyncio.run(
        apps_router.update_persona('persona-1', persona_data=json.dumps(payload), file=file, uid='uid-1')
    )


def test_persona_patch_upload_failure_keeps_old_logo_and_cleans_staging(monkeypatch, storage, staging):
    def _boom(path, app_id):
        raise RuntimeError('gcs down')

    monkeypatch.setattr(apps_router, 'upload_app_logo', _boom)
    with pytest.raises(RuntimeError):
        _persona_patch(monkeypatch, storage, {'name': 'Ada'}, file=_Upload())

    assert storage == []
    assert not list(staging.iterdir())


def test_persona_patch_success_deletes_old_logo_after_db_write(monkeypatch, storage, staging):
    _persona_patch(monkeypatch, storage, {'name': 'Ada'}, file=_Upload())

    assert storage == [('upload', 'persona-1'), ('db', NEW_LOGO), ('delete', OLD_LOGO)]
    assert not list(staging.iterdir())


@pytest.mark.parametrize('stored_accounts', [None, 'absent'])
@pytest.mark.parametrize('payload', [{'connected_accounts': None}, {}, {'connected_accounts': ['omi']}])
def test_persona_patch_tolerates_null_or_absent_connected_accounts(monkeypatch, storage, stored_accounts, payload):
    stored = dict(PERSONA)
    if stored_accounts == 'absent':
        stored.pop('connected_accounts', None)
    else:
        stored['connected_accounts'] = stored_accounts

    result = _persona_patch(monkeypatch, storage, payload, stored=stored)

    assert result['status'] == 'ok'
    prompted = [e for e in storage if e[0] == 'prompt']
    assert bool(prompted) == ('omi' in (payload.get('connected_accounts') or []))


# ---------- create app: staging file cleanup ----------


def test_upload_logo_unlinks_staging_on_success_and_failure(monkeypatch, storage, staging):
    assert apps_router._upload_logo('app-1', b'png') == NEW_LOGO
    assert not list(staging.iterdir())

    monkeypatch.setattr(apps_router, 'upload_app_logo', MagicMock(side_effect=RuntimeError('gcs down')))
    with pytest.raises(RuntimeError):
        apps_router._upload_logo('app-1', b'png')
    assert not list(staging.iterdir())


# ---------- connected_accounts migration ----------


def test_migration_continues_past_a_bad_persona(monkeypatch):
    personas = [
        {'id': 'bad', 'name': 'Bad', 'connected_accounts': None},
        {'id': 'good', 'name': 'Good'},
        {'id': 'done', 'name': 'Done', 'connected_accounts': ['omi']},
    ]
    written = []

    async def _prompt(uid, persona):
        if persona['id'] == 'bad':
            raise RuntimeError('llm down')
        return 'prompt'

    monkeypatch.setattr(apps_router, 'run_blocking', _run_blocking)
    monkeypatch.setattr(apps_router, 'generated_compute_configured', lambda: False)
    monkeypatch.setattr(apps_router, 'get_omi_persona_apps_by_uid_db', lambda uid: personas)
    monkeypatch.setattr(apps_router, 'generate_persona_prompt', _prompt)
    monkeypatch.setattr(apps_router, 'generate_persona_desc', lambda uid, name: 'desc')
    monkeypatch.setattr(apps_router, 'update_app_in_db', lambda data: written.append(dict(data)))
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda pid: None)

    asyncio.run(apps_router.update_omi_persona_connected_accounts('uid-1'))

    assert [(w['id'], w['connected_accounts']) for w in written] == [('good', ['omi'])]


# ---------- generate_persona_prompt ----------


@pytest.mark.parametrize('persona', [{'name': 'Ada'}, {'name': 'Ada', 'connected_accounts': None}])
def test_generate_persona_prompt_tolerates_missing_connected_accounts(monkeypatch, persona):
    async def _rb(executor, fn, *args, **kwargs):
        if fn is utils_apps.get_user_name:
            return 'Ada'
        if fn is utils_apps.get_conversations or isinstance(fn, MagicMock):
            return []
        return 'condensed'

    monkeypatch.setattr(utils_apps, 'run_blocking', _rb)
    monkeypatch.setattr(utils_apps, 'MemoryService', MagicMock())
    monkeypatch.setattr(utils_apps, 'track_usage', lambda *a, **k: contextlib.nullcontext())
    twitter = MagicMock(side_effect=AssertionError('twitter must not be read'))
    monkeypatch.setattr(utils_apps, 'get_twitter_timeline', twitter)

    prompt = asyncio.run(utils_apps.generate_persona_prompt('uid-1', persona))

    assert 'Ada' in prompt
    twitter.assert_not_called()
