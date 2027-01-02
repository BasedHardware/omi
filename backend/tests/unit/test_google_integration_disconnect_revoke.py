import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient

from routers import integrations


@pytest.mark.parametrize('app_key', ['gmail', 'google_calendar'])
@pytest.mark.parametrize('unavailable', [True, False])
def test_google_revoke_runs_in_background_after_local_delete(monkeypatch, app_key, unavailable):
    events = []

    def post(url, *, data, timeout):
        events.append(('revoke', url, data))
        if unavailable:
            raise TimeoutError()
        return integrations.httpx.Response(200, request=integrations.httpx.Request('POST', url))

    monkeypatch.setattr(integrations.httpx, 'post', post)
    monkeypatch.setattr(integrations.users_db, 'get_integration', lambda *_: {'refresh_token': 'refresh'})
    monkeypatch.setattr(
        integrations.users_db, 'delete_integration', lambda *args: events.append(('delete', args)) or True
    )

    bg = BackgroundTasks()
    integrations.delete_integration(app_key, bg, 'user')
    # Local deletion happens synchronously; revocation is deferred to BackgroundTasks.
    assert events == [('delete', ('user', 'google_calendar'))]
    assert len(bg.tasks) == 1

    app = FastAPI()
    app.include_router(integrations.router)
    app.dependency_overrides[integrations.auth.get_current_user_uid] = lambda: 'user'
    events.clear()
    with TestClient(app) as client:
        resp = client.delete(f'/v1/integrations/{app_key}')
    assert resp.status_code == 204
    assert events == [
        ('delete', ('user', 'google_calendar')),
        ('revoke', 'https://oauth2.googleapis.com/revoke', {'token': 'refresh'}),
    ]


def test_x_revoke_runs_in_background_after_fenced_disconnect(monkeypatch):
    events = []
    monkeypatch.setattr(
        integrations.users_db, 'get_integration', lambda *_: {'connected': True, 'refresh_token': 'x-refresh'}
    )
    monkeypatch.setattr(
        integrations.x_connector,
        'disconnect',
        lambda uid, *, revoke=True: events.append(('disconnect', uid, revoke)) or 'x-refresh',
    )
    monkeypatch.setattr(integrations.x_connector, '_revoke', lambda token: events.append(('revoke_x', token)))

    bg = BackgroundTasks()
    integrations.delete_integration('x', bg, 'user')
    assert events == [('disconnect', 'user', False)]
    assert len(bg.tasks) == 1
