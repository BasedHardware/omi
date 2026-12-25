"""Fakes for loading utils.other.endpoints without Firebase, Firestore or Redis."""

import types
from pathlib import Path
from unittest.mock import MagicMock

BACKEND_DIR = Path(__file__).resolve().parents[2]


class InvalidIdTokenError(Exception):
    pass


def build_auth_endpoint_fakes():
    database_pkg = types.ModuleType("database")
    database_pkg.__path__ = [str(BACKEND_DIR / "database")]
    utils_pkg = types.ModuleType("utils")
    utils_pkg.__path__ = [str(BACKEND_DIR / "utils")]
    utils_other_pkg = types.ModuleType("utils.other")
    utils_other_pkg.__path__ = [str(BACKEND_DIR / "utils" / "other")]

    firebase_admin_stub = types.ModuleType("firebase_admin")
    firebase_auth_stub = types.ModuleType("firebase_admin.auth")
    firebase_admin_stub.auth = firebase_auth_stub
    for name in ("CertificateFetchError", "ExpiredIdTokenError", "RevokedIdTokenError"):
        setattr(firebase_auth_stub, name, type(name, (Exception,), {}))
    firebase_auth_stub.InvalidIdTokenError = InvalidIdTokenError
    # Every test here exercises the invalid-token fallback paths (ADMIN_KEY or
    # LOCAL_DEVELOPMENT), so an always-invalid token is the right default.
    firebase_auth_stub.verify_id_token = MagicMock(side_effect=InvalidIdTokenError("Invalid token"))
    firebase_auth_stub.get_user = MagicMock()

    database_client_stub = types.ModuleType("database._client")
    database_client_stub.db = MagicMock()
    database_client_stub.document_id_from_seed = MagicMock(return_value="doc-id")

    database_redis_stub = types.ModuleType("database.redis_db")
    database_redis_stub.check_rate_limit = MagicMock(return_value=True)
    database_redis_stub.try_acquire_listen_lock = MagicMock(return_value=True)
    database_redis_stub.try_acquire_user_platform_write_lock = MagicMock(return_value=True)

    directory_pkg = types.ModuleType("database.directory")
    directory_pkg.__path__ = []
    directory_router_stub = types.ModuleType("database.directory.router")
    directory_router_stub.routing_active = lambda: False
    directory_router_stub.cached_plane = lambda _uid: 'firestore'
    directory_router_stub.DirectoryRoutingUnavailable = RuntimeError

    users_stub = types.ModuleType("database.users")
    users_stub.record_user_platform = MagicMock()
    users_stub.record_client_device = MagicMock()

    fakes = {
        "database": database_pkg,
        "database.directory": directory_pkg,
        "database.directory.router": directory_router_stub,
        "utils": utils_pkg,
        "utils.other": utils_other_pkg,
        "firebase_admin": firebase_admin_stub,
        "firebase_admin.auth": firebase_auth_stub,
        "database._client": database_client_stub,
        "database.redis_db": database_redis_stub,
        "database.users": users_stub,
        "utils.executors": None,
        "utils.other.endpoints": None,
    }
    return fakes
