"""App/persona PATCH routes: logo replacement is upload-first, and a null `connected_accounts` never 500s.

Logo: the PATCH routes deleted the stored GCS logo *before* uploading the new one, so a failed
upload left Firestore pointing at a deleted object; the `_temp/apps/{id}.png` staging file was
never removed. Now the upload happens first, the staging file is always unlinked, and the old
logo is deleted only after the DB write and only when its URL differs from the new one.

connected_accounts: a stored `null` made `'omi' not in None` raise TypeError and a missing key made
`persona['connected_accounts']` raise KeyError. Migration and prompt cases: test_persona_connected_accounts.py.

Seam: route functions are called directly with collaborators patched; no HTTP, Firestore or GCS.
"""

import asyncio
import json
import os
from unittest.mock import MagicMock

import pytest

import routers.apps as apps_router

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


@pytest.fixture
def failing_upload(monkeypatch, storage):
    monkeypatch.setattr(apps_router, 'upload_app_logo', MagicMock(side_effect=RuntimeError('gcs down')))
    return storage


def _stub_app_store(monkeypatch, events, stored):
    """Shared by both PATCH routes: read returns `stored`, writes are recorded, cache drop is a no-op."""
    monkeypatch.setattr(apps_router, 'get_available_app_by_id', lambda app_id, uid, fresh=False: dict(stored))
    monkeypatch.setattr(apps_router, 'update_app_in_db', lambda data: events.append(('db', data.get('image'))))

    def _save(persona_id, uid, edit, **_):
        events.append(('db', edit.get('image')))
        return {**stored, **edit}

    monkeypatch.setattr(apps_router, 'save_persona_edit', _save)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda *a, **k: None)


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
    _stub_app_store(monkeypatch, events, stored)
    monkeypatch.setattr(apps_router, 'upsert_app_payment_link', lambda *a, **k: None)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda *a, **k: None)
    return apps_router.update_app('app-1', app_data=json.dumps({'name': 'App'}), file=_Upload(), uid='owner')


def test_app_patch_upload_failure_keeps_old_logo_and_db_and_cleans_staging(monkeypatch, failing_upload, staging):
    with pytest.raises(RuntimeError):
        _app_patch(monkeypatch, failing_upload)

    assert failing_upload == []  # no delete of the old logo, no DB write
    assert not list(staging.iterdir())


def test_app_patch_keeps_published_logo_during_review(monkeypatch, storage, staging):
    assert _app_patch(monkeypatch, storage) == {'status': 'ok'}

    upload, write = storage
    assert upload[0] == 'upload' and upload[1].startswith('app-1-')
    assert write == ('db', NEW_LOGO)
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
    _stub_app_store(monkeypatch, events, stored)
    monkeypatch.setattr(apps_router, 'claim_username', lambda *a: None)
    monkeypatch.setattr(apps_router, 'generate_persona_desc', lambda uid, name, sources: 'generated')
    monkeypatch.setattr(apps_router, 'generated_compute_configured', lambda: False)

    async def _prompt(uid, persona):
        events.append(('prompt', persona.get('connected_accounts')))
        return 'prompt'

    monkeypatch.setattr(apps_router, 'generate_persona_prompt', _prompt)
    return asyncio.run(
        apps_router.update_persona('persona-1', persona_data=json.dumps(payload), file=file, uid='uid-1')
    )


def test_persona_patch_upload_failure_keeps_old_logo_and_cleans_staging(monkeypatch, failing_upload, staging):
    with pytest.raises(RuntimeError):
        _persona_patch(monkeypatch, failing_upload, {'name': 'Ada'}, file=_Upload())

    assert failing_upload == []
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


def test_upload_logo_unlinks_staging_on_success(storage, staging):
    assert apps_router._upload_logo('app-1', b'png') == NEW_LOGO  # pyright: ignore[reportPrivateUsage]
    assert not list(staging.iterdir())


def test_upload_logo_unlinks_staging_on_failure(failing_upload, staging):
    with pytest.raises(RuntimeError):
        apps_router._upload_logo('app-1', b'png')  # pyright: ignore[reportPrivateUsage]
    assert not list(staging.iterdir())


def test_a_username_another_account_holds_is_a_409(monkeypatch):
    def taken(_username, _uid):
        raise ValueError('username_taken')

    monkeypatch.setattr(apps_router, 'run_blocking', _run_blocking)
    monkeypatch.setattr(apps_router, 'claim_username', taken)

    with pytest.raises(apps_router.HTTPException) as error:
        asyncio.run(apps_router._claim_username('alice', 'uid-b'))  # pyright: ignore[reportPrivateUsage]
    assert error.value.status_code == 409
