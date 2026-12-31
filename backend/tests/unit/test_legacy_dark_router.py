import json

from routers import sync


def test_v1_sync_local_files_is_gone():
    response = sync.sync_local_files(uid='test-uid')
    assert response.status_code == 410
    assert json.loads(response.body)['code'] == 'sync_v1_retired'
    assert response.headers['deprecation'] == 'true'
