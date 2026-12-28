from datetime import datetime, timezone
import json
from unittest.mock import MagicMock

import pytest

from scripts.admin import backfill_pendant_use as fill


def test_counts_only_dry_run_and_resume(tmp_path, monkeypatch, capsys):
    client = MagicMock(project='test')
    query = client.collection.return_value
    for method in (query.order_by, query.select, query.limit, query.start_after):
        method.return_value = query
    user = MagicMock(id='private')
    user.to_dict.return_value = {'subscription': {'plan': 'basic'}}
    query.document.return_value.get.return_value = user
    query.get.side_effect = [[user], []]
    monkeypatch.setattr(fill._client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(fill, 'pendant_use_by', lambda *a, **k: datetime(2026, 1, 1, tzinfo=timezone.utc))
    monkeypatch.setattr('sys.argv', ['fill', '--checkpoint', str(tmp_path / 'dry.json'), '--limit', '1'])
    old = fill.os.umask(0o077)
    try:
        assert fill.main() == 0
        assert json.loads(capsys.readouterr().out) == dict(scanned=1, would_set=1, errors=0, complete=0)
        assert fill.main() == 0
        assert json.loads(capsys.readouterr().out)['complete'] == 1
    finally:
        fill.os.umask(old)
    query.where.assert_not_called()
    query.document.assert_called_with('private')
    query.start_after.assert_called_once_with({'__name__': query.document.return_value})
    user.reference.update.assert_not_called()


def test_write_once_and_undo_after_upgrade(monkeypatch):
    client = MagicMock()
    user = MagicMock(id='private')
    client.collection.return_value.document.return_value.get.return_value = user
    data = {'subscription': {'plan': 'free'}}
    user.to_dict.return_value = data
    witness = datetime(2026, 1, 1, tzinfo=timezone.utc)
    read = MagicMock(return_value=witness)
    monkeypatch.setattr(fill, 'pendant_use_by', read)
    assert fill.process(client, user, 0, apply=True, undo=False) == 'written'
    client.write_option.assert_called_once_with(last_update_time=user.update_time)
    user.reference.update.assert_called_once_with(
        {fill.PENDANT_USE_BY: witness}, option=client.write_option.return_value
    )
    data[fill.PENDANT_USE_BY] = witness
    assert fill.process(client, user, 0, apply=True, undo=False) == 'already_set'
    data['subscription'] = {'plan': 'unlimited', 'current_period_end': 4102444800}
    assert fill.process(client, user, 0, apply=True, undo=True) == 'deleted'
    user.reference.update.assert_called_with(
        {fill.PENDANT_USE_BY: fill.DELETE_FIELD}, option=client.write_option.return_value
    )
    del data[fill.PENDANT_USE_BY]
    assert fill.process(client, user, 0, apply=True, undo=False) == 'skipped'
    read.assert_called_once()


def test_failed_page_can_be_retried_without_advancing(tmp_path, monkeypatch):
    client = MagicMock(project='test')
    query = client.collection.return_value
    for method in (query.order_by, query.select, query.limit):
        method.return_value = query
    user = MagicMock(id='private')
    user.to_dict.return_value = {'subscription': {'plan': 'basic'}}
    query.document.return_value.get.return_value = user
    query.get.return_value = [user]
    checkpoint = tmp_path / 'write.json'
    read = MagicMock(side_effect=[RuntimeError('unavailable'), None, None])
    monkeypatch.setattr(fill, 'pendant_use_by', read)
    assert fill.sweep(client, checkpoint, 2, apply=True)['errors'] == 1
    assert not checkpoint.exists()
    assert fill.sweep(client, checkpoint, 2, apply=True)['complete'] == 1
    user.reference.update.assert_not_called()


@pytest.mark.parametrize(
    'data',
    [
        {},
        {'subscription': {'plan': 'unlimited', 'current_period_end': 1}},
    ],
)
def test_sweep_includes_effective_basic_accounts(tmp_path, monkeypatch, data):
    client = MagicMock(project='test')
    users = client.collection.return_value
    user = MagicMock(id='legacy')
    user.to_dict.return_value = {}
    users.order_by.return_value.select.return_value.limit.return_value.get.return_value = [user]
    ref = users.document.return_value
    ref.get.return_value.to_dict.return_value = data
    witness = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(fill, 'pendant_use_by', lambda *a, **k: witness)

    counts = fill.sweep(client, tmp_path / 'fill.json', 2, apply=True)

    assert counts['written'] == 1
    users.where.assert_not_called()
    ref.set.assert_not_called()
    user.reference.update.assert_called_once_with(
        {fill.PENDANT_USE_BY: witness}, option=client.write_option.return_value
    )
