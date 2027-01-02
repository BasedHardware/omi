from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import HTTPException

from database import action_items as db
from utils import task_sync


@pytest.fixture
def export(monkeypatch):
    item = {'id': 'task', 'description': 'Call'}
    ref = Mock()
    client = Mock()
    client.collection.return_value.document.return_value.collection.return_value.document.return_value = ref
    tx = Mock()
    tx_state = {'wrote': False}

    def read(transaction):
        assert transaction is tx
        assert not tx_state['wrote'], 'Firestore transactions must read before writing'
        return Mock(exists=bool(item), to_dict=lambda: dict(item))

    def update(fields):
        for key, value in fields.items():
            if value is db.firestore.DELETE_FIELD:
                item.pop(key, None)
            else:
                item[key] = value
        return True

    def tx_update(target, fields):
        tx_state['wrote'] = True
        return target.update(fields)

    def run_tx(_client, body):
        tx_state['wrote'] = False
        return body(tx)

    ref.get.side_effect = read
    ref.update.side_effect = update
    tx.update.side_effect = tx_update
    monkeypatch.setattr(db, 'db', client)
    monkeypatch.setattr(db, 'run_in_transaction', run_tx)
    monkeypatch.setattr(db, 'get_action_item', lambda *_: dict(item))
    monkeypatch.setattr(db, 'update_action_item', lambda uid, key, fields: update(fields))
    provider = Mock(return_value=httpx.Response(201, json={'id': 'external'}))
    client_type = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: client_type(transport=httpx.MockTransport(provider), **kw))

    async def sync(attempt=None):
        return await task_sync._sync_to_cloud_service(
            'uid', 'todoist', {'access_token': 'token'}, dict(item), attempt=attempt
        )

    return item, provider, sync


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'fields, reason',
    [
        ({'exported': True}, 'already_exported'),
        ({'export_claim': 'creating', 'export_claim_at': datetime.now(timezone.utc)}, 'export_uncertain'),
    ],
)
async def test_existing_export_skips_provider(export, fields, reason):
    item, provider, sync = export
    item.update(fields)
    assert await sync() == {'synced': reason == 'already_exported', 'platform': 'todoist', 'reason': reason}
    provider.assert_not_called()


@pytest.mark.asyncio
async def test_expired_claim_can_be_reclaimed(export):
    item, provider, sync = export
    item['export_claim'] = 'creating'
    item['export_claim_at'] = datetime.now(timezone.utc) - db.EXPORT_CLAIM_TTL - timedelta(seconds=1)
    result = await sync()
    assert result['synced'] is True
    assert item['exported'] is True
    assert 'export_claim' not in item
    assert 'export_claim_at' not in item
    provider.assert_called_once()


@pytest.mark.asyncio
async def test_pre_send_exception_releases_claim(export, monkeypatch):
    item, provider, sync = export
    monkeypatch.setattr(
        task_sync,
        'create_task_internal',
        AsyncMock(side_effect=HTTPException(status_code=401, detail='token refresh failed')),
    )
    with pytest.raises(HTTPException):
        await sync()
    assert 'export_claim' not in item
    assert 'export_claim_at' not in item
    provider.assert_not_called()


@pytest.mark.asyncio
async def test_lost_marker_write_cannot_repeat_create(export, monkeypatch):
    item, provider, sync = export
    monkeypatch.setattr(db, 'update_action_item', Mock(side_effect=RuntimeError('write failed')))
    with pytest.raises(RuntimeError, match='write failed'):
        await sync(task_sync._CloudAttempt())
    assert item['export_claim'] == 'creating'
    assert isinstance(item['export_claim_at'], datetime)
    assert (await sync())['reason'] == 'export_uncertain'
    provider.assert_called_once()


@pytest.mark.asyncio
async def test_rejected_create_allows_one_retry(export):
    item, provider, sync = export
    provider.side_effect = [httpx.Response(400), httpx.Response(201, json={'id': 'external'})]
    assert not (await sync())['synced']
    assert 'export_claim' not in item
    assert 'export_claim_at' not in item
    assert (await sync())['synced']
    assert item['exported'] and 'export_claim' not in item
    assert (await sync())['reason'] == 'already_exported'
    assert provider.call_count == 2


@pytest.mark.asyncio
async def test_ambiguous_response_keeps_claim(export):
    item, provider, sync = export
    provider.return_value = httpx.Response(503)
    assert not (await sync())['synced']
    assert item['export_claim'] == 'creating'
    assert isinstance(item['export_claim_at'], datetime)
    assert (await sync())['reason'] == 'export_uncertain'
    provider.assert_called_once()


@pytest.mark.asyncio
async def test_missing_token_releases_claim_without_a_request(export):
    item, provider, sync = export
    result = await task_sync._sync_to_cloud_service('uid', 'todoist', {}, dict(item))
    assert not result['synced']
    assert 'export_claim' not in item
    provider.assert_not_called()
    assert (await sync())['synced']
    provider.assert_called_once()


def test_claim_rechecks_document_inside_transaction(export):
    item, _, _ = export
    assert db.claim_action_item_export('uid', 'task') == 'claimed'
    assert db.claim_action_item_export('uid', 'task') == 'in_progress'
    item['exported'] = True
    assert db.claim_action_item_export('uid', 'task') == 'already_exported'
    item.clear()
    assert db.claim_action_item_export('uid', 'task') == 'missing'
