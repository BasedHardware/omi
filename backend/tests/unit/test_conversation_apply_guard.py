"""The maintenance CLI refuses apply before acquiring a client or changing a checkpoint."""

import pytest

from scripts import hide_deleted_conversations as repair


def test_apply_refuses_before_io(monkeypatch, tmp_path, capsys):
    checkpoint = tmp_path / 'position.json'
    monkeypatch.setattr(repair, 'get_firestore_client', lambda: pytest.fail('unexpected database access'))
    assert repair.main(['--apply', '--checkpoint', str(checkpoint)]) != 0
    assert 'applying is turned off until merged sources are handled' in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
