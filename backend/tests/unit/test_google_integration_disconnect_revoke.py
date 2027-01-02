import pytest

from routers import integrations


@pytest.mark.parametrize('app', ['gmail', 'google_calendar'])
@pytest.mark.parametrize('unavailable', [True, False])
def test_google_revoke_precedes_local_delete(monkeypatch, app, unavailable):
    calls = []

    def post(url, *, data, timeout):
        calls.append((url, data))
        if unavailable:
            raise TimeoutError()
        return integrations.httpx.Response(200, request=integrations.httpx.Request('POST', url))

    monkeypatch.setattr(integrations.httpx, 'post', post)
    monkeypatch.setattr(integrations.users_db, 'get_integration', lambda *_: {'refresh_token': 'refresh'})
    monkeypatch.setattr(integrations.users_db, 'delete_integration', lambda *args: calls.append(args) or True)
    integrations.delete_integration(app, 'user')
    assert calls == [('https://oauth2.googleapis.com/revoke', {'token': 'refresh'}), ('user', 'google_calendar')]
