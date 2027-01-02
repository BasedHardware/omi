from utils.http_client import WEBHOOK_BODY_CAP, ResponseTooLarge, send_bounded
import asyncio
import threading
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Iterator
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from testing.import_isolation import load_module_fresh, stub_modules

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _module(name: str, **attributes: Any) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


class _InvalidIdTokenError(Exception):
    pass


class _App:
    def __init__(self, **values: Any):
        self.id = values.get('id', 'app-1')
        self.name = values.get('name', 'Test App')
        self.image = None
        self.capabilities = values.get('capabilities', [])
        self.private = False
        self.disabled = False
        self.approved = True
        self.uid = None
        self.is_paid = False
        self.external_integration = SimpleNamespace(
            app_home_url=values.get('home', 'https://app.test/complete'),
            setup_completed_url=None,
            actions=[],
            triggers_on=None,
        )
        self.proactive_notification = None

    def model_dump(self, *, mode: str) -> dict[str, Any]:
        return {'capabilities': self.capabilities}

    def works_externally(self) -> bool:
        return False

    @classmethod
    def deserialize_safe(cls, data: Any) -> '_App | None':
        return cls(**data) if data else None


@contextmanager
def _loaded_oauth_router() -> Iterator[tuple[ModuleType, ModuleType, ModuleType]]:
    firebase_auth = _module(
        'firebase_admin.auth',
        verify_id_token=lambda _token: {'uid': 'user-1'},
        InvalidIdTokenError=_InvalidIdTokenError,
    )
    firebase_admin = _module('firebase_admin', auth=firebase_auth)
    firebase_admin.__path__ = []  # type: ignore[attr-defined]
    apps_db = _module('database.apps', get_app_by_id_db=lambda _app_id: {'id': 'app-1'})
    redis_db = _module(
        'database.redis_db',
        enable_app=Mock(),
    )
    apps = _module(
        'utils.apps',
        get_available_app_by_id=lambda app_id, uid, **kwargs: apps_db.get_app_by_id_db(app_id),
        is_user_app_enabled=lambda _uid, _app_id: True,
        get_is_user_paid_app=lambda _app_id, _uid: True,
        can_tester_access_app=lambda _uid, _app_id: False,
        disabled_app_install_detail=lambda _app, _uid: 'disabled',
        is_app_creator_deletion_blocked=lambda _app: False,
    )
    app_model = _module(
        'models.app',
        App=_App,
        ActionType=SimpleNamespace(
            CREATE_MEMORY=SimpleNamespace(value='create_memory'),
            CREATE_FACTS=SimpleNamespace(value='create_facts'),
            READ_CONVERSATIONS=SimpleNamespace(value='read_conversations'),
            READ_MEMORIES=SimpleNamespace(value='read_memories'),
            READ_TASKS=SimpleNamespace(value='read_tasks'),
        ),
    )

    class _UnsafeWebhookURLError(Exception):
        pass

    http_client = _module(
        'utils.http_client',
        get_auth_client=lambda: None,
        WEBHOOK_BODY_CAP=WEBHOOK_BODY_CAP,
        ResponseTooLarge=ResponseTooLarge,
        send_bounded=send_bounded,
        get_pinned_delivery_client=lambda: None,
        # Passthrough: none of this file's tests exercise the setup_completed_url
        # branch (default is_user_app_enabled=True skips it), so this only needs
        # to satisfy the import and match safe_request_target's (url, extra) shape.
        safe_request_target=lambda url: (url, {'headers': {}, 'extensions': {}}),
        UnsafeWebhookURLError=_UnsafeWebhookURLError,
    )
    endpoints = _module(
        'utils.other.endpoints',
        enforce_account_deletion_http_access=lambda _uid: None,
    )

    with stub_modules(
        {
            'firebase_admin': firebase_admin,
            'firebase_admin.auth': firebase_auth,
            'database.apps': apps_db,
            'database.redis_db': redis_db,
            'utils.apps': apps,
            'utils.http_client': http_client,
            'utils.other.endpoints': endpoints,
            'models.app': app_model,
        }
    ):
        oauth = load_module_fresh('routers.oauth', str(BACKEND_DIR / 'routers' / 'oauth.py'))
        yield oauth, firebase_auth, apps_db


def test_oauth_token_routes_auth_and_app_reads_to_owned_executors() -> None:
    with _loaded_oauth_router() as (oauth, firebase_auth, apps_db):
        calls: list[tuple[Any, Any, tuple[Any, ...]]] = []

        async def tracking_run_blocking(executor: Any, func: Any, *args: Any, **kwargs: Any) -> Any:
            calls.append((executor, func, args))
            return func(*args, **kwargs)

        oauth.run_blocking = tracking_run_blocking

        result = asyncio.run(
            oauth.oauth_token(
                firebase_id_token='token',
                app_id='app-1',
                state='opaque',
                csrf_token='matching-csrf-token',
                oauth_csrf_cookie='matching-csrf-token',
            )
        )

        assert result == {
            'uid': 'user-1',
            'redirect_url': 'https://app.test/complete',
            'state': 'opaque',
        }
        assert [(executor, func) for executor, func, _args in calls] == [
            (oauth.critical_executor, firebase_auth.verify_id_token),
            (oauth.db_executor, oauth.enforce_account_deletion_http_access),
            (oauth.db_executor, oauth.get_available_app_by_id),
            (oauth.db_executor, oauth.is_user_app_enabled),
        ]


def test_oauth_token_auto_enable_saves_requested_access() -> None:
    with _loaded_oauth_router() as (oauth, _firebase_auth, apps_db):
        oauth.is_user_app_enabled = lambda _uid, _app_id: False
        apps_db.get_app_by_id_db = lambda app_id: {'id': app_id, 'capabilities': ['chat']}
        asyncio.run(
            oauth.oauth_token(
                firebase_id_token='token',
                app_id='app-1',
                state='opaque',
                csrf_token='matching-csrf-token',
                oauth_csrf_cookie='matching-csrf-token',
                oauth_access_cookie=oauth._oauth_access_digest('app-1', {'capability:chat'}),
            )
        )
        oauth.enable_app.assert_called_once_with('user-1', 'app-1', True, {'capability:chat'})


def test_oauth_token_verification_keeps_the_event_loop_responsive() -> None:
    with _loaded_oauth_router() as (oauth, firebase_auth, _apps_db):

        async def exercise() -> None:
            entered = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()

            def blocking_verify(_token: str) -> dict[str, str]:
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(timeout=2)
                return {'uid': 'user-1'}

            firebase_auth.verify_id_token = blocking_verify
            task = asyncio.create_task(
                oauth.oauth_token(
                    firebase_id_token='token',
                    app_id='app-1',
                    csrf_token='matching-csrf-token',
                    oauth_csrf_cookie='matching-csrf-token',
                )
            )
            try:
                await asyncio.wait_for(entered.wait(), timeout=2)
                tick = asyncio.Event()
                loop.call_soon(tick.set)
                await asyncio.wait_for(tick.wait(), timeout=1)
                assert not task.done()
            finally:
                release.set()

            assert (await asyncio.wait_for(task, timeout=2))['uid'] == 'user-1'

        asyncio.run(exercise())


def test_oauth_token_preserves_invalid_token_status() -> None:
    with _loaded_oauth_router() as (oauth, firebase_auth, _apps_db):
        firebase_auth.verify_id_token = lambda _token: (_ for _ in ()).throw(_InvalidIdTokenError('invalid'))

        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                oauth.oauth_token(
                    firebase_id_token='bad',
                    app_id='app-1',
                    csrf_token='matching-csrf-token',
                    oauth_csrf_cookie='matching-csrf-token',
                )
            )

        assert exc.value.status_code == 401
        assert 'Invalid Firebase ID token' in exc.value.detail
