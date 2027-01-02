"""The live memory probe uses the selected Firebase test account."""

import importlib
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import scripts

gauntlet = importlib.import_module('.memory-continuity-gauntlet', package=scripts.__name__)


def test_live_probe_requires_firebase_even_with_admin_key(monkeypatch):
    monkeypatch.delenv('MEM_GAUNTLET_FORCE_HERMETIC', raising=False)
    monkeypatch.delenv('MEM_GAUNTLET_FIREBASE_ID_TOKEN', raising=False)
    monkeypatch.setenv('ADMIN_KEY', 'unused-test-key')
    monkeypatch.setenv('MEM_GAUNTLET_UID', 'unused-target')
    assert gauntlet.live_env_probe()[:2] == (False, 'missing_MEM_GAUNTLET_FIREBASE_ID_TOKEN')


@pytest.mark.parametrize('status', [200, 403, 503, 401])
def test_live_probe_uses_only_firebase_identity(monkeypatch, tmp_path, status):
    monkeypatch.delenv('MEM_GAUNTLET_FORCE_HERMETIC', raising=False)
    monkeypatch.setenv('MEM_GAUNTLET_API_URL', 'https://test.invalid')
    monkeypatch.setenv('MEM_GAUNTLET_FIREBASE_ID_TOKEN', ' test-id-token ')
    monkeypatch.setenv('MEM_GAUNTLET_UID', 'unused-target')
    health = MagicMock()
    health.return_value.__enter__.return_value.status = 200
    monkeypatch.setattr(gauntlet.urllib.request, 'urlopen', health)
    probe = MagicMock(return_value=(status, {'detail': 'test-id-token'}))
    monkeypatch.setattr(gauntlet, 'http_get_json', probe)
    args = SimpleNamespace(run_id='test', run_dir=tmp_path, suite='capture', live=True)
    runner = gauntlet.MemoryContinuityGauntlet(args)
    mode, _, url = runner.resolve_mode()
    assert mode == 'live'
    runner.run_suite('capture', mode, url)
    probe.assert_called_once_with('https://test.invalid/v3/memories', {'Authorization': 'Bearer test-id-token'})
    result = runner.suite_results['capture']
    assert result.status == ('FAIL' if status == 401 else 'GO')
    assert 'test-id-token' not in repr(result)
