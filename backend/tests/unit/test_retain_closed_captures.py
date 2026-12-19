"""Operator entry point tests with no Firestore connection."""

import json
from datetime import timedelta
from unittest.mock import Mock

import pytest

from scripts import retain_closed_captures as migration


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
