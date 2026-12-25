"""A provider answer about an old sign-in must not change the connection stored since.

Runs the real request, refresh and Firestore write; only the provider and the store are fakes.
"""

import httpx
import pytest

from database import users as users_db
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import task_integrations_ops as ops

UID = "uid-1"
FAR = "2099-01-01T00:00:00+00:00"
OLD = {"connected": True, "access_token": "old", "expires_at": FAR, "workspace_gid": "w1", "list_id": "l1"}
NEW = {"connected": True, "access_token": "new", "expires_at": FAR, "workspace_gid": "w2", "list_id": "l2"}
APPS = ["todoist", "clickup", "asana"]


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("ASANA_CLIENT_ID", "id")
    monkeypatch.setenv("ASANA_CLIENT_SECRET", "secret")
    fake = StrictFirestore()
    monkeypatch.setattr(users_db, "get_firestore_client", lambda: fake)
    monkeypatch.setattr(users_db, "db", fake)
    return fake


def _path(app_key):
    return ("users", UID, "task_integrations", app_key)


def _seed(store, app_key, connection):
    if connection is None:
        store.rows.pop(_path(app_key), None)
    else:
        store.rows[_path(app_key)] = dict(connection)


async def _create(app_key, sign_in, provider):
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        return await ops.create_task_internal(UID, app_key, dict(sign_in), "Call back", client=client)


@pytest.mark.asyncio
@pytest.mark.parametrize("app_key", APPS)
@pytest.mark.parametrize("now_stored", [NEW, None], ids=["signed-in-again", "removed"])
async def test_a_late_401_leaves_what_replaced_the_sign_in_alone(store, app_key, now_stored):
    _seed(store, app_key, OLD)

    def provider(request):
        _seed(store, app_key, now_stored)
        return httpx.Response(401)

    await _create(app_key, OLD, provider)

    assert store.rows.get(_path(app_key)) == now_stored


@pytest.mark.asyncio
@pytest.mark.parametrize("app_key", APPS)
async def test_a_401_for_the_stored_sign_in_marks_it_and_keeps_the_destination(store, app_key):
    _seed(store, app_key, OLD)

    await _create(app_key, OLD, lambda request: httpx.Response(401))

    stored = store.rows[_path(app_key)]
    assert stored["connected"] is False
    assert (stored["access_token"], stored["workspace_gid"], stored["list_id"]) == ("old", "w1", "l1")


@pytest.mark.asyncio
@pytest.mark.parametrize("now_stored", [{**NEW, "refresh_token": "r2"}, None], ids=["signed-in-again", "removed"])
@pytest.mark.parametrize(
    "refresh_answer",
    [
        httpx.Response(400, json={"error": "invalid_grant"}),
        httpx.Response(200, json={"access_token": "refreshed", "refresh_token": "r1b", "expires_in": 3600}),
    ],
    ids=["refused", "accepted"],
)
async def test_a_late_refresh_leaves_what_replaced_the_sign_in_alone(store, now_stored, refresh_answer):
    sign_in = {**OLD, "refresh_token": "r1"}
    _seed(store, "asana", sign_in)
    tokens = []

    def provider(request):
        if request.url.path.endswith("oauth_token"):
            _seed(store, "asana", now_stored)
            return refresh_answer
        tokens.append(request.headers["Authorization"])
        return httpx.Response(401 if tokens[-1] == "Bearer old" else 201, json={"data": {"gid": "t1"}})

    result = await _create("asana", sign_in, provider)

    assert store.rows.get(_path("asana")) == now_stored
    assert "Bearer refreshed" not in tokens
    accepted_and_replaced = refresh_answer.status_code == 200 and now_stored is not None
    assert result["success"] is accepted_and_replaced


@pytest.mark.asyncio
async def test_a_refreshed_token_that_is_refused_late_leaves_a_newer_sign_in_alone(store):
    sign_in = {**OLD, "refresh_token": "r1"}
    _seed(store, "asana", sign_in)

    def provider(request):
        if request.url.path.endswith("oauth_token"):
            return httpx.Response(200, json={"access_token": "refreshed", "expires_in": 3600})
        if request.headers["Authorization"] == "Bearer refreshed":
            _seed(store, "asana", NEW)
        return httpx.Response(401)

    await _create("asana", sign_in, provider)

    assert store.rows[_path("asana")] == NEW


@pytest.mark.asyncio
async def test_a_refresh_of_the_stored_sign_in_is_saved(store):
    sign_in = {**OLD, "refresh_token": "r1"}
    _seed(store, "asana", sign_in)

    def provider(request):
        if request.url.path.endswith("oauth_token"):
            return httpx.Response(200, json={"access_token": "refreshed", "expires_in": 3600})
        return httpx.Response(401 if request.headers["Authorization"] == "Bearer old" else 201, json={"data": {}})

    assert (await _create("asana", sign_in, provider))["success"] is True

    stored = store.rows[_path("asana")]
    assert (stored["connected"], stored["access_token"], stored["refresh_token"]) == (True, "refreshed", "r1")
    assert stored["workspace_gid"] == "w1"


@pytest.mark.asyncio
async def test_an_expired_sign_in_with_no_refresh_token_leaves_a_newer_one_alone(store):
    _seed(store, "asana", NEW)

    await ops.ensure_valid_oauth_token(UID, "asana", {**OLD, "expires_at": "2020-01-01T00:00:00+00:00"})

    assert store.rows[_path("asana")] == NEW
