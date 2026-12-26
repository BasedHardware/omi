"""Every service that serves an upload route admits recordings as old as backend-sync does.

``sync_local_files_v2`` answers both ``/v2/sync-local-files`` and ``/v2/capture-receipts/upload``. Production
sends the first to backend-sync and the second to backend. backend carried no ``SYNC_BACKFILL_MAX_AGE_SECONDS``,
so it ran the 30-day code default next to backend-sync's 60 days. The phone treats the refusal
(422 ``backfill_lookback_exceeded``) as final.
"""

from functools import lru_cache
from pathlib import Path

import pytest
import yaml

from routers import sync as router
from tests.unit.test_sync_capture_time_skew import _default_skew, _filename, client  # noqa: F401
from utils.sync import lanes

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

RUNTIME_ENV = Path(__file__).resolve().parents[2] / 'deploy' / 'runtime_env.yaml'
SETTING = 'SYNC_BACKFILL_MAX_AGE_SECONDS'
DAY = 86400
# These run main:app, which mounts routers.sync.
UPLOAD_HOSTS = {'backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration', 'backend-listen'}
OTHER_APPS = {'pusher', 'parakeet', 'parakeet-lid', 'config_map'}
# The service production's load balancer sends each upload path to.
SERVED_BY = {'/v2/sync-local-files': 'backend-sync', '/v2/capture-receipts/upload': 'backend'}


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


def _post(client, path, age_seconds):
    # Rebuilding the sparse receipt body needs stored audio; the age check runs after it.
    client.app.dependency_overrides[router.shared_receipt_http.expand_upload] = lambda: None
    return client.post(path, files=[('files', (_filename(-age_seconds), bytes(32), 'application/octet-stream'))])


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_every_manifest_service_is_classified(environment):
    assert set(_services(environment)) - OTHER_APPS == UPLOAD_HOSTS


def test_every_upload_path_is_classified():
    paths = {
        route.path for route in router.router.routes if getattr(route, 'endpoint', None) is router.sync_local_files_v2
    }
    assert paths == set(SERVED_BY)


@pytest.mark.parametrize('environment', ['dev', 'prod'])
@pytest.mark.parametrize('service', sorted(UPLOAD_HOSTS))
def test_no_upload_host_has_a_shorter_limit_than_backend_sync(environment, service, monkeypatch):
    assert _limit(environment, service, monkeypatch) >= _limit(environment, 'backend-sync', monkeypatch)


@pytest.mark.parametrize('path', sorted(SERVED_BY))
def test_prod_accepts_a_31_day_old_recording_on_both_paths(client, monkeypatch, path):
    _limit('prod', SERVED_BY[path], monkeypatch)
    response = _post(client, path, 31 * DAY)
    assert response.status_code == 202, response.text


@pytest.mark.parametrize('path', sorted(SERVED_BY))
def test_prod_refuses_a_recording_past_the_limit_on_both_paths(client, monkeypatch, path):
    limit = _limit('prod', SERVED_BY[path], monkeypatch)
    response = _post(client, path, limit + 3600)
    assert response.status_code == 422, response.text
    assert response.json()['code'] == 'backfill_lookback_exceeded'
