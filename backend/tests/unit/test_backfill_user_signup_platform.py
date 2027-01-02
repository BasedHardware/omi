"""scripts/backfill_user_signup_platform.py: writes only with --apply and a real timestamp."""

import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import scripts.backfill_user_signup_platform as script

CREATED = datetime(2026, 6, 1, tzinfo=timezone.utc)


class _User:
    def __init__(self, uid, created_at):
        self.id = uid
        self.sets = []
        self.reference = self
        self._created_at = created_at

    def to_dict(self):
        return {}

    def collection(self, _name):
        token = SimpleNamespace(id='ios_device', to_dict=lambda: {'created_at': self._created_at})
        return SimpleNamespace(stream=lambda: [token])

    def set(self, data, merge):
        self.sets.append(data)


@pytest.fixture
def users(monkeypatch):
    rows = [_User('dated', CREATED), _User('undated', None)]
    query = SimpleNamespace(stream=lambda: list(rows))
    query.order_by = query.limit = query.start_after = lambda *_: query
    monkeypatch.setattr('database.batch_privacy_write_fence.install_write_fence', lambda: None)
    monkeypatch.setattr(script.fa, 'get_app', lambda: None)
    monkeypatch.setattr(script.fa, 'initialize_app', lambda: None)
    monkeypatch.setattr(script, 'migration_firestore_client', lambda _app: SimpleNamespace(collection=lambda _: query))
    return {row.id: row for row in rows}


def _run(monkeypatch, *argv):
    monkeypatch.setattr(sys, 'argv', ['backfill', '--no-scan-conversations', '--page-sleep', '0', *argv])
    script.main()


@pytest.mark.parametrize('argv', [[], ['--dry-run']])
def test_without_apply_nothing_is_written(monkeypatch, users, argv):
    _run(monkeypatch, *argv)
    assert all(user.sets == [] for user in users.values())


def test_apply_skips_a_user_whose_signal_has_no_timestamp(monkeypatch, users, tmp_path):
    checkpoint = tmp_path / 'checkpoint'
    _run(monkeypatch, '--apply', '--checkpoint', str(checkpoint))
    assert users['undated'].sets == []
    assert [write['signup_platform_at'] for write in users['dated'].sets] == [CREATED]
    assert checkpoint.read_bytes() == b'undated'


def test_force_without_confirm_exits_2(monkeypatch, users):
    with pytest.raises(SystemExit) as exit_info:
        _run(monkeypatch, '--apply', '--force')
    assert exit_info.value.code == 2
    assert all(user.sets == [] for user in users.values())


@pytest.mark.parametrize('broken', ['fcm_tokens', 'conversations'])
def test_a_failed_scan_writes_nothing_and_freezes_the_checkpoint(monkeypatch, users, tmp_path, broken):
    user = users['dated']
    conversation = SimpleNamespace(to_dict=lambda: {'source': 'desktop', 'created_at': CREATED})
    scan = user.collection

    def collection(name):
        if name == broken:
            raise RuntimeError('deadline')
        if name == 'fcm_tokens':
            return scan(name)
        query = SimpleNamespace(stream=lambda: [conversation])
        query.order_by = query.limit = lambda *_: query
        return query

    user.collection = collection
    checkpoint = tmp_path / 'checkpoint'
    monkeypatch.setattr(sys, 'argv', ['backfill', '--page-sleep', '0', '--apply', '--checkpoint', str(checkpoint)])
    script.main()
    assert user.sets == []
    assert not checkpoint.exists()
