"""Operator entry point tests with no Firestore connection."""

import json
from datetime import timedelta
from unittest.mock import Mock

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
import pytest

from scripts import retain_closed_captures as migration
from scripts import retention_control as control


def test_strict_finish_and_only_explicit_closed_in_progress():
    row = dict(status='in_progress', record_audio_closed=True)
    assert not migration.cohort(row)
    for value in (None, 0, 'old', migration.CUTOFF, migration.CUTOFF + timedelta(seconds=1)):
        assert not migration.cohort({**row, 'finished_at': value})
    row['finished_at'] = migration.CUTOFF - timedelta(microseconds=1)
    assert migration.cohort(row)
    assert not migration.cohort({**row, 'status': 'processing'})
    assert not migration.cohort({**row, 'record_audio_closed': 1})


@pytest.mark.parametrize('extra', [['--apply'], ['--rollback'], ['--pages', '10001'], ['--rate', '0']])
def test_read_only_tier_fails_before_client(extra, monkeypatch, capsys):
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    client = Mock(side_effect=AssertionError)
    monkeypatch.setattr(migration, 'get_firestore_client', client)
    with pytest.raises(SystemExit):
        migration.main(['--checkpoint', 'private-path', '--expected-eligible', '1', *extra])
    client.assert_not_called()
    assert json.loads(capsys.readouterr().err) == {'invalid_arguments': 1}


def test_default_dry_run_count_gate_and_private_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(migration.logging, 'disable', Mock())
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    client = Mock(_database_string=migration.TARGET)
    monkeypatch.setattr(migration, 'get_firestore_client', lambda: client)
    scan = Mock(side_effect=RuntimeError('private-doc'))
    monkeypatch.setattr(migration, 'scan_page', scan)
    path = tmp_path / 'private'
    flags = ['--checkpoint', str(path)]
    assert migration.main(flags) == 1
    scan.assert_called_once()
    assert path.stat().st_mode & 0o077 == 0
    assert migration.main([*flags, '--apply', '--expected-eligible', '0']) == 1
    with migration.checkpoint(path, False) as db:
        db.execute('UPDATE run SET complete=1')
    db.close()
    assert migration.main([*flags, '--apply', '--expected-eligible', '1']) == 1
    assert not client.mock_calls
    for line in capsys.readouterr().out.splitlines():
        assert json.loads(line)['paused'] == 1
        assert 'private' not in line


def test_equal_finish_cursor_round_trips_all_nanos(tmp_path, monkeypatch):
    finish = DatetimeWithNanoseconds.from_rfc3339('2026-12-01T00:00:00.123456789Z')
    doc = Mock(update_time=finish)
    doc.reference.path = 'users/synthetic/conversations/end'
    doc.to_dict.return_value = dict(status='in_progress', record_audio_closed=True, finished_at=finish)
    query = Mock()
    for method in ('where', 'order_by', 'select', 'limit', 'start_after'):
        getattr(query, method).return_value = query
    query.get.side_effect = [[doc], []]
    monkeypatch.setattr(migration, 'closed', lambda client: query)
    monkeypatch.setattr(migration, 'PAGE', 1)
    client = Mock()
    path = tmp_path / 'private'
    db = migration.checkpoint(path, True)
    assert migration.scan_page(client, db)
    db.close()
    db = migration.checkpoint(path, False)
    assert not migration.scan_page(client, db)
    db.close()
    stamp, ref = query.start_after.call_args.args[0]
    assert stamp.timestamp_pb() == finish.timestamp_pb()
    client.document.assert_called_once_with(doc.reference.path)
    assert ref is client.document.return_value


def test_retention_requires_existing_privacy_channel_and_positive_ack(monkeypatch):
    from database import batch_go_privacy as privacy

    send = Mock()
    monkeypatch.setattr(privacy, '_send', send)
    monkeypatch.setattr(privacy, '_target', lambda: None)
    path = 'users/synthetic/conversations/recording'
    with pytest.raises(RuntimeError):
        migration.fence(path, migration.CUTOFF, 'before', action='block')
    send.assert_not_called()
    url = 'https://workerd.example/internal/batch/privacy'
    monkeypatch.setattr(privacy, '_target', lambda: (url, 'audience'))
    migration.fence(path, migration.CUTOFF, 'before', action='block')
    send.assert_called_once_with(
        (url + '/record-retention', 'audience'),
        dict(
            uid='synthetic',
            conversation_id='recording',
            operation_at=migration.CUTOFF.isoformat(),
            document_version='before',
            action='block',
        ),
    )
    send.side_effect = RuntimeError('unconfirmed')
    with pytest.raises(RuntimeError):
        migration.fence(path, migration.CUTOFF, 'after', action='undo')
    assert send.call_args.args[1]['action'] == 'undo'


@pytest.mark.parametrize('mode', ['--apply', '--rollback'])
def test_prod_operator_cannot_write_even_with_matching_count(mode, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    client = Mock(side_effect=AssertionError)
    monkeypatch.setattr(migration, 'get_firestore_client', client)
    path = tmp_path / 'private'
    with migration.checkpoint(path, True) as db:
        db.execute('UPDATE run SET complete=1')
    db.close()
    assert migration.main(['--checkpoint', str(path), mode, '--expected-eligible', '0']) == 1
    client.assert_not_called()
    assert json.loads(capsys.readouterr().out) == {'paused': 1}


@pytest.mark.parametrize('project,host', [('based-hardware', '127.0.0.1:9999'), ('demo-test', None)])
def test_controller_refuses_non_fixture_clients(project, host):
    client = Mock(project=project, _emulator_host=host)
    with pytest.raises(PermissionError):
        control.initialize(client)
    client.document.assert_not_called()
