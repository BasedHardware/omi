from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from scripts import voice_scratch_lifecycle as release

SCRATCH_RULE = {'action': {'type': 'Delete'}, 'condition': {'daysSinceCustomTime': 0}}
EXISTING_RULE = {'action': {'type': 'Delete'}, 'condition': {'isLive': False}}
SIMILAR_RULE = {'action': {'type': 'Delete'}, 'condition': {'daysSinceCustomTime': 0, 'matchesPrefix': ['other/']}}


def test_preview_repeat_apply_and_rollback_preserve_bucket_rules(monkeypatch, capsys):
    original = [EXISTING_RULE, SIMILAR_RULE]
    rules = deepcopy(original)
    generation = 15
    session = MagicMock()
    credentials = MagicMock()
    monkeypatch.setattr(release.google.auth, 'default', MagicMock(return_value=(credentials, None)))
    monkeypatch.setattr(release, 'AuthorizedSession', MagicMock())
    release.AuthorizedSession.return_value.__enter__.return_value = session

    def get(_url, *, params, timeout):
        assert params == {'fields': 'metageneration,lifecycle'}
        return SimpleNamespace(
            status_code=200,
            json=lambda: {'metageneration': str(generation), 'lifecycle': {'rule': deepcopy(rules)}},
        )

    def patch(_url, *, params, json, timeout):
        nonlocal generation
        assert params == {'ifMetagenerationMatch': str(generation), 'fields': 'metageneration'}
        assert list(json) == ['lifecycle']
        generation += 1
        rules[:] = deepcopy(json['lifecycle']['rule'])
        return SimpleNamespace(status_code=200)

    session.get.side_effect = get
    session.patch.side_effect = patch
    args = ['--bucket', 'syncing-local']
    assert release.main(args) == 0
    session.patch.assert_not_called()
    assert rules == original
    assert release.main([*args, '--write']) == 0
    assert rules == [*original, SCRATCH_RULE]
    assert release.main([*args, '--write']) == 0
    assert session.patch.call_count == 1
    assert rules == [*original, SCRATCH_RULE]
    assert release.main([*args, '--remove', '--write']) == 0
    assert release.main([*args, '--remove', '--write']) == 0
    assert session.patch.call_count == 2
    assert rules == original
    assert '"status": "no_change"' in capsys.readouterr().out


def test_update_conflict_preserves_concurrent_changes():
    session = MagicMock()
    session.get.return_value.status_code = 200
    session.get.return_value.json.return_value = {'metageneration': '15'}
    session.patch.return_value.status_code = 412
    with pytest.raises(RuntimeError, match='changed concurrently'):
        release.update_lifecycle(session, 'syncing-local', SCRATCH_RULE, remove=False, write=True)
    session.get.assert_called_once()
    session.patch.assert_called_once()


def test_release_rejects_the_derived_bucket_before_authentication(monkeypatch):
    auth = MagicMock()
    monkeypatch.setattr(release.google.auth, 'default', auth)
    with pytest.raises(SystemExit) as exc:
        release.main(['--bucket', 'omi-audio-derived-uc1', '--write'])
    assert exc.value.code == 2
    auth.assert_not_called()
