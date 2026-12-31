"""Every service that serves an upload route admits recordings as old as backend-sync does.

The upload paths are ``/v2/sync-local-files`` and ``/v2/capture-receipts/upload``. Production
sends the first to backend-sync and the second to backend. backend carried no ``SYNC_BACKFILL_MAX_AGE_SECONDS``,
so it ran the 30-day code default next to backend-sync's 60 days. The phone treats the refusal
(422 ``backfill_lookback_exceeded``) as final.
"""

from functools import lru_cache
from pathlib import Path

import pytest
import yaml


from utils.sync import lanes

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

RUNTIME_ENV = Path(__file__).resolve().parents[2] / 'deploy' / 'runtime_env.yaml'
SETTING = 'SYNC_BACKFILL_MAX_AGE_SECONDS'
# These run main:app, which mounts routers.sync.
UPLOAD_HOSTS = {'backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration', 'backend-listen'}
OTHER_APPS = {'pusher', 'parakeet', 'parakeet-lid', 'config_map'}


@lru_cache(maxsize=1)
def _environments():
    return yaml.load(RUNTIME_ENV.read_text(), Loader=_YAML_LOADER)['environments']


def _services(environment):
    manifest = _environments()[environment]
    return {**manifest['cloud_run']['services'], **manifest['gke']}


def _limit(environment, service, monkeypatch):
    """The limit this service enforces: its manifest value, or the code default when it has none."""
    value = (_services(environment)[service]['env'].get(SETTING) or {}).get('value')
    if value is None:
        monkeypatch.delenv(SETTING, raising=False)
    else:
        monkeypatch.setenv(SETTING, value)
    return lanes.maximum_backfill_age_seconds()


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_every_manifest_service_is_classified(environment):
    assert set(_services(environment)) - OTHER_APPS == UPLOAD_HOSTS


@pytest.mark.parametrize('environment', ['dev', 'prod'])
@pytest.mark.parametrize('service', sorted(UPLOAD_HOSTS))
def test_no_upload_host_has_a_shorter_limit_than_backend_sync(environment, service, monkeypatch):
    assert _limit(environment, service, monkeypatch) >= _limit(environment, 'backend-sync', monkeypatch)
