import hashlib
import hmac
import json
import os
import time
from typing import Any, Callable, Dict, Optional, TypeVar, cast

from fastapi import Depends, Header, HTTPException, WebSocketException
from fastapi import Request
from starlette.websockets import WebSocket
from firebase_admin import auth
from firebase_admin.auth import CertificateFetchError, ExpiredIdTokenError, InvalidIdTokenError, RevokedIdTokenError
import logging

from database.directory import router as directory_router
from config import directory_routing
from config.rollout_cohorts import load_rollout_cohorts
import redis as redis_pkg

from database.redis_db import check_rate_limit, try_acquire_listen_lock
from database import users as users_db
from database.firestore_tier_context import bind_request_owner
from database.account_deletion_policy import ACCOUNT_DELETION_GRACE_STATUS, account_deletion_blocks_access
from database.users import record_client_device, record_user_platform
from utils.account_cutover.access import (
    cutover_enforcement_enabled,
    enforce_account_cutover_http_access,
    enforce_account_cutover_ws_access,
    is_cutover_control_path,
)
from utils.api_key_families import FIREBASE_FAMILY, wrong_key_family_detail
from utils.client_device import resolve_client_device
from utils.byok import (
    extract_byok_from_websocket,
    set_validated_byok_keys,
    validate_byok_request,
    validate_byok_websocket_keys,
)
from utils.executors import ExecutorSaturatedError, critical_executor, db_executor, run_blocking
from utils.rate_limit_config import RATE_POLICIES, RATE_LIMIT_SHADOW, get_effective_limit
from utils.other.raise_site import tag_raise_site
from utils.other.request_deadline import (
    RequestDeadlineExceeded,
    await_within_request_deadline,
    call_within_request_deadline,
    request_deadline_exceeded,
)
from database.fsr_read_cache import request_read_scope

logger = logging.getLogger(__name__)

WS_AUTH_CODE_TOKEN_REFRESH = 4001
WS_AUTH_CODE_RELOGIN_REQUIRED = 4004
WS_AUTH_CODE_ACCOUNT_DELETION = 4005
WS_AUTH_CODE_ACCOUNT_CUTOVER = 4006


def _resolve_request_plane_or_503(uid, *, request=None, signup_platform=None, signup_os=None) -> None:
    if is_cutover_control_path(getattr(getattr(request, 'url', None), 'path', '')):
        return
    try:
        if not directory_router.routing_active():
            return
        directory_router.resolve(uid, signup_platform=signup_platform, signup_os=signup_os)
    except (directory_router.DirectoryRoutingUnavailable, ValueError) as exc:
        raise tag_raise_site(
            HTTPException(status_code=503, detail={'code': 'directory_routing_unavailable', 'retryable': True}),
            'directory_routing_unavailable',
        ) from exc


def _resolve_request_plane_ws(uid: str) -> None:
    try:
        _resolve_request_plane_or_503(uid)
    except HTTPException as exc:
        raise WebSocketException(code=1013, reason='directory_routing_unavailable') from exc


def _executor_saturated_http_exception(error: ExecutorSaturatedError) -> HTTPException:
    """Return the retryable HTTP response for bounded critical-work overload."""
    return tag_raise_site(
        HTTPException(
            status_code=503,
            detail='Service temporarily unavailable. Try again shortly.',
            headers={'Retry-After': '1'},
        ),
        'executor_saturated',
    )


async def run_critical_ws(fn: Callable[..., Any], *args: Any) -> Any:
    """Run critical WebSocket work and turn overload into a retryable close frame."""
    try:
        return await run_blocking(critical_executor, fn, *args)
    except ExecutorSaturatedError as error:
        raise WebSocketException(code=1013, reason='Service temporarily unavailable; retry shortly.') from error


def get_user_deletion_wipe_status(uid: str) -> str | None:
    """Read deletion state; Redis faults always fall back to the durable authority."""
    return cast(Callable[[str], str | None], users_db.get_user_deletion_wipe_status)(uid)


def _account_deletion_status(uid: str) -> str | None:
    """Read deletion state, failing closed if the durable authority is unavailable."""
    try:
        return get_user_deletion_wipe_status(uid)
    except Exception as error:
        logger.error(
            'Account-deletion auth fence unavailable error_type=%s',
            type(error).__name__,
        )
        raise tag_raise_site(
            HTTPException(
                status_code=503,
                detail={'code': 'account_deletion_state_unavailable', 'retryable': True},
            ),
            'account_deletion_state_unavailable',
        ) from error


def enforce_account_deletion_http_access(uid: str, *, allow_grace_erase_now: bool = False) -> None:
    bind_request_owner(uid)
    status = _account_deletion_status(uid)
    if allow_grace_erase_now and status == ACCOUNT_DELETION_GRACE_STATUS:
        return
    if account_deletion_blocks_access(status):
        raise HTTPException(
            status_code=403,
            detail={
                'code': 'account_pending_deletion' if status == 'pending_deletion' else 'account_deletion_in_progress',
                'status': status,
                'retryable': False,
            },
        )


def enforce_account_deletion_ws_access(uid: str) -> None:
    bind_request_owner(uid)
    try:
        status = _account_deletion_status(uid)
    except HTTPException as error:
        raise WebSocketException(
            code=1013,
            reason='Account deletion state unavailable; retry later',
        ) from error
    if account_deletion_blocks_access(status):
        raise WebSocketException(
            code=WS_AUTH_CODE_ACCOUNT_DELETION,
            reason='Account deletion in progress',
        )


def get_user(uid: str) -> Any:
    return auth.get_user(uid)  # type: ignore[reportUnknownVariableType,reportUnknownMemberType]  # firebase_admin auth untyped


_AUDIT_USER_AGENT_MAX = 128
_AUDIT_ADMIN_USER_MAX = 64
_AUDIT_CLIENT_IP_MAX = 64
_AUDIT_PATH_MAX = 256


def _audit_text(value: Any, limit: int) -> str:
    """One-line, bounded header text for an audit record."""
    text = ''.join(ch for ch in str(value or '') if ch >= ' ' and ch != '\x7f').strip()
    return text[:limit]


def _admin_key_audit_fields(request: Any) -> Dict[str, str]:
    """Caller attribution for an ADMIN_KEY use. Never reads credential headers or the query."""
    if request is None:
        return {'method': 'unknown', 'path': 'unknown', 'client_ip': 'unknown', 'user_agent': 'unknown'}
    headers: Any = getattr(request, 'headers', None) or {}
    method = getattr(request, 'method', None) or ('WS' if isinstance(request, WebSocket) else 'unknown')
    path = _audit_text(getattr(getattr(request, 'url', None), 'path', None), _AUDIT_PATH_MAX) or 'unknown'
    client_ip = _audit_text(str(headers.get('x-forwarded-for', '') or '').split(',')[0], _AUDIT_CLIENT_IP_MAX)
    if not client_ip:
        client_ip = getattr(getattr(request, 'client', None), 'host', None) or 'unknown'
    fields = {
        'method': str(method),
        'path': path,
        'client_ip': str(client_ip),
        'user_agent': _audit_text(headers.get('user-agent', ''), _AUDIT_USER_AGENT_MAX) or 'unknown',
    }
    admin_user = _audit_text(headers.get('x-admin-user', ''), _AUDIT_ADMIN_USER_MAX)
    if admin_user:
        fields['x_admin_user'] = admin_user
    return fields


def _log_admin_key_impersonation(admin_key: str, impersonated_uid: str, request: Any) -> None:
    """Audit one ADMIN_KEY impersonation: caller attribution and a key fingerprint, never the key."""
    fields: Dict[str, str] = {
        'event': 'admin_key_impersonation',
        'auth_surface': 'python',
        'impersonated_uid': impersonated_uid,
        **_admin_key_audit_fields(request),
        'key_fingerprint': hashlib.sha256(admin_key.encode('utf-8')).hexdigest()[:8],
    }
    logger.warning(
        'ADMIN_KEY auth used to impersonate uid=%s %s',
        impersonated_uid,
        ' '.join(f'{key}={value}' for key, value in fields.items() if key != 'impersonated_uid'),
        extra=fields,
    )


def verify_token(token: str, *, request: Any = None) -> str:
    """
    Verify a Firebase token or ADMIN_KEY and return the uid.

    Args:
        token: The token to verify (Firebase ID token or ADMIN_KEY format)
        request: The FastAPI Request or WebSocket, when there is one, for the
            ADMIN_KEY audit record's caller attribution

    Returns:
        The user's uid

    Raises:
        InvalidIdTokenError: If the token is invalid
    """
    # ADMIN_KEY impersonation: token format is "<ADMIN_KEY><uid>" (kept as-is —
    # this exact concatenation is depended on by this repo's own integration
    # tests, the listen/sync test stacks, and the production
    # memory-continuity-gauntlet smoke test, so changing the format would
    # break first-party tooling, not just close a hole). What actually
    # changes: the prefix compare is constant-time instead of `startswith`
    # (closes a timing side-channel on ADMIN_KEY itself), every successful
    # use is logged so impersonation is auditable instead of silent, and
    # ADMIN_KEY_AUTH_ENABLED lets an operator who doesn't need this feature
    # turn it off entirely — default stays "true" so existing deployments
    # and CI that already rely on it keep working unchanged.
    admin_key = os.getenv('ADMIN_KEY')
    if admin_key and os.getenv('ADMIN_KEY_AUTH_ENABLED', 'true').lower() == 'true':
        if len(admin_key) < 16:
            logger.warning('ADMIN_KEY is under 16 chars — trivially guessable if this deployment is internet-facing')
        candidate = token[: len(admin_key)].encode()
        if hmac.compare_digest(candidate, admin_key.encode()) and len(token) > len(admin_key):
            impersonated_uid = token[len(admin_key) :]
            _log_admin_key_impersonation(admin_key, impersonated_uid, request)
            return impersonated_uid

    # Verify Firebase token
    try:
        decoded_token = cast(Any, auth.verify_id_token(token))  # type: ignore[reportUnknownMemberType]  # firebase_admin auth untyped
        return decoded_token['uid']
    except InvalidIdTokenError:
        # Only honored when no real Firebase credential is configured — every
        # legitimate LOCAL_DEVELOPMENT=true path (hermetic e2e harness, the
        # auth-emulator dev harness) already unsets or never sets these, and
        # every real deployment sets one to talk to the real project (see
        # main.py's firebase_admin.initialize_app branches). This keeps the
        # bypass inert the moment real credentials are present, without
        # requiring test paths to change what they already do.
        # A keyless deployment has no credential variable at all; its
        # customer-data project pin marks it as real just the same.
        no_real_credential = not (
            os.getenv('SERVICE_ACCOUNT_JSON')
            or os.getenv('GOOGLE_APPLICATION_CREDENTIALS')
            or os.getenv('FIREBASE_AUTH_CREDENTIALS_PATH')
            or os.getenv('OMI_CUSTOMER_DATA_PROJECT')
        )
        if os.getenv('LOCAL_DEVELOPMENT') == 'true' and no_real_credential:
            return '123'
        raise


def get_current_user_uid_for_deletion_status(
    authorization: str = Header(None),
    _x_app_platform: str = Header(None, alias='X-App-Platform'),
    _x_device_id_hash: str = Header(None, alias='X-Device-Id-Hash'),
    _x_app_version: str = Header(None, alias='X-App-Version'),
    _read_scope: Any = Depends(request_read_scope),
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
) -> str:
    """Authenticate the owner without opening ordinary account access.

    Used by the account-deletion status, restore, and erase-now endpoints,
    which must remain reachable while the normal auth fence blocks a
    pending-deletion account. The optional client headers preserve the
    released delete-account contract without running registration, device,
    BYOK, or content-recovery side effects.
    """
    if not authorization:
        raise HTTPException(status_code=401, detail='Authorization header not found')
    if len(str(authorization).split(' ')) != 2:
        raise HTTPException(status_code=401, detail='Invalid authorization token')
    token = authorization.split(' ')[1]
    key_family_mismatch = wrong_key_family_detail(token, FIREBASE_FAMILY)
    if key_family_mismatch:
        raise HTTPException(status_code=401, detail=key_family_mismatch)
    try:
        return verify_token(token, request=request)
    except InvalidIdTokenError as error:
        logger.error(error)
        raise HTTPException(status_code=401, detail='Invalid authorization token') from error


def _enforce_cutover_http_if_request(uid: str, request: Request | None) -> None:
    """Apply cutover fencing only when FastAPI injected a Request.

    Direct unit-test / helper callers keep the established
    ``get_current_user_uid(authorization=...)`` API. Request-aware enforcement
    runs for real HTTP dependency injection without rewriting those callers.
    """

    if request is None or not cutover_enforcement_enabled():
        return
    enforce_account_cutover_http_access(
        uid,
        method=request.method,
        path=request.url.path,
        headers=request.headers,
    )


def _recover_locked_content_if_request(uid: str, request: Request | None) -> None:
    if request is not None and request.method in {'GET', 'POST', 'PATCH', 'PUT'}:
        from utils.locked_content_recovery import recover_locked_content

        recover_locked_content(uid)


def _auth_deadline_exceeded_exception() -> HTTPException:
    """The tagged retryable 503 for a spent auth budget."""
    return tag_raise_site(
        HTTPException(
            status_code=503,
            detail={'code': 'auth_deadline_exceeded', 'retryable': True},
            headers={'Retry-After': '1'},
        ),
        'auth_deadline_exceeded',
    )


def _enforce_auth_deadline() -> None:
    """Answer a retryable 503 once the request's auth budget is spent.

    Only the from-segments route sets a budget (``utils.other.request_deadline``);
    every other caller is a no-op. The check runs between auth steps, so a chain
    of slow Firestore reads cannot hold the request past the client's own pool
    deadline. The whole chain is also bounded by
    ``call_within_request_deadline``, which abandons a single in-flight call that
    outlives the budget.
    """
    if not request_deadline_exceeded():
        return
    raise _auth_deadline_exceeded_exception()


def get_current_user_uid_readonly(
    authorization: str = Header(None),
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request
    _read_scope: Any = Depends(request_read_scope),
) -> str:
    """Verify owner and security fences without device/platform/recovery writes."""
    uid = get_current_user_uid_for_deletion_status(
        authorization=authorization, _read_scope=_read_scope, request=request
    )
    enforce_account_deletion_http_access(uid)
    _enforce_cutover_http_if_request(uid, request)
    _resolve_request_plane_or_503(uid, request=request)
    validate_byok_request(uid)
    return uid


def get_current_user_uid(
    authorization: str = Header(None),
    x_app_platform: str = Header(None, alias='X-App-Platform'),
    x_device_id_hash: str = Header(None, alias='X-Device-Id-Hash'),
    x_app_version: str = Header(None, alias='X-App-Version'),
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
    _read_scope: Any = Depends(request_read_scope),
) -> str:
    """Authenticate, enforce account fences and BYOK, then optional registration/recovery.

    The whole chain runs inside the request deadline when the route sets one, so
    a single stalled identity or Firestore call cannot hold the request past the
    client's own pool deadline. Every other caller has no budget and runs inline.
    """
    try:
        return call_within_request_deadline(
            _resolve_current_user_uid,
            authorization,
            x_app_platform,
            x_device_id_hash,
            x_app_version,
            request,
        )
    except RequestDeadlineExceeded as error:
        raise _auth_deadline_exceeded_exception() from error


def _resolve_current_user_uid(
    authorization: str | None,
    x_app_platform: str | None,
    x_device_id_hash: str | None,
    x_app_version: str | None,
    request: Request | None,
) -> str:
    if not authorization:
        raise HTTPException(status_code=401, detail="Authorization header not found")
    elif len(str(authorization).split(' ')) != 2:
        raise HTTPException(status_code=401, detail="Invalid authorization token")

    token = authorization.split(' ')[1]
    key_family_mismatch = wrong_key_family_detail(token, FIREBASE_FAMILY)
    if key_family_mismatch:
        raise HTTPException(status_code=401, detail=key_family_mismatch)

    try:
        uid = verify_token(token, request=request)
    except InvalidIdTokenError as e:
        logger.error(e)
        raise HTTPException(status_code=401, detail="Invalid authorization token")
    enforce_account_deletion_http_access(uid)
    _enforce_cutover_http_if_request(uid, request)
    _resolve_request_plane_or_503(uid, request=request, signup_platform=x_app_platform)
    _enforce_auth_deadline()

    # Content-free telemetry and surface intent avoid customer-store
    # registration/recovery writes; security fences above and BYOK still apply.
    if getattr(getattr(request, 'url', None), 'path', None) in {'/v1/telemetry/fleet', '/v1/users/client-state'}:
        validate_byok_request(uid)
        return uid

    _enforce_auth_deadline()
    try:
        record_user_platform(uid, x_app_platform)
    except Exception as e:  # noqa: BLE001 — telemetry must never fail the request
        logger.debug("record_user_platform swallowed error for uid=%s: %s", uid, e)
    _enforce_auth_deadline()

    try:
        device_ctx = resolve_client_device(
            x_app_platform=x_app_platform,
            x_device_id_hash=x_device_id_hash,
            x_app_version=x_app_version,
        )
    except Exception as e:  # noqa: BLE001 — telemetry must never fail the request
        logger.debug("record_client_device swallowed error for uid=%s: %s", uid, e)
    else:
        _enforce_auth_deadline()
        try:
            record_client_device(
                uid,
                client_device_id=device_ctx.client_device_id,
                platform=device_ctx.platform,
                app_version=device_ctx.app_version,
            )
        except Exception as e:  # noqa: BLE001 — telemetry must never fail the request
            logger.debug("record_client_device swallowed error for uid=%s: %s", uid, e)
    _enforce_auth_deadline()

    # BYOK enrollment is cached; requests without BYOK headers do no work.
    validate_byok_request(uid)
    _enforce_auth_deadline()

    _recover_locked_content_if_request(uid, request)
    _enforce_auth_deadline()

    load_rollout_cohorts(uid)
    _enforce_auth_deadline()
    return uid


def get_current_user_uid_no_byok_validation(
    authorization: str = Header(None),
    x_app_platform: str = Header(None, alias='X-App-Platform'),
    x_device_id_hash: str = Header(None, alias='X-Device-Id-Hash'),
    x_app_version: str = Header(None, alias='X-App-Version'),
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
    _read_scope: Any = Depends(request_read_scope),
) -> str:
    """Auth dependency that skips BYOK fingerprint validation.

    Used ONLY by the BYOK activation/deactivation endpoints — those need to
    update Firestore fingerprints, so validating the old fingerprints first
    would deadlock key rotation.
    """
    if not authorization:
        raise HTTPException(status_code=401, detail="Authorization header not found")
    elif len(str(authorization).split(' ')) != 2:
        raise HTTPException(status_code=401, detail="Invalid authorization token")

    token = authorization.split(' ')[1]
    key_family_mismatch = wrong_key_family_detail(token, FIREBASE_FAMILY)
    if key_family_mismatch:
        raise HTTPException(status_code=401, detail=key_family_mismatch)

    try:
        uid = verify_token(token, request=request)
    except InvalidIdTokenError as e:
        logger.error(e)
        raise HTTPException(status_code=401, detail="Invalid authorization token")
    enforce_account_deletion_http_access(uid)
    _enforce_cutover_http_if_request(uid, request)
    _resolve_request_plane_or_503(uid, request=request, signup_platform=x_app_platform)

    try:
        record_user_platform(uid, x_app_platform)
    except Exception as e:  # noqa: BLE001 — telemetry must never fail the request
        logger.debug("record_user_platform swallowed error for uid=%s: %s", uid, e)

    try:
        device_ctx = resolve_client_device(
            x_app_platform=x_app_platform,
            x_device_id_hash=x_device_id_hash,
            x_app_version=x_app_version,
        )
        record_client_device(
            uid,
            client_device_id=device_ctx.client_device_id,
            platform=device_ctx.platform,
            app_version=device_ctx.app_version,
        )
    except Exception as e:  # noqa: BLE001 — telemetry must never fail the request
        logger.debug("record_client_device swallowed error for uid=%s: %s", uid, e)

    return uid


class _WebSocketTokenRejected(WebSocketException):
    """The auth boundary rejected the supplied credentials."""


def _verify_ws_auth(authorization: str, websocket: WebSocket | None = None) -> str:
    """Common WebSocket auth — verifies token, returns uid.

    Raises WebSocketException instead of HTTPException(401) so the ASGI server
    sends a proper WebSocket close frame (not a handshake crash). Auth failures
    use 1008 by default, 4001 when the client should refresh its token, and
    4004 when it should force re-login.
    """
    if not authorization:
        raise _WebSocketTokenRejected(code=1008, reason="Authorization header not found")
    elif len(str(authorization).split(' ')) != 2:
        raise _WebSocketTokenRejected(code=1008, reason="Invalid authorization token")

    try:
        token = authorization.split(' ')[1]
        uid = verify_token(token, request=websocket)
        return uid
    except (InvalidIdTokenError, CertificateFetchError) as e:
        close_code, reason = _get_ws_auth_close(e)
        _log_ws_auth_rejection(close_code, e)
        if not isinstance(e, CertificateFetchError):
            raise _WebSocketTokenRejected(code=close_code, reason=reason) from e
        raise WebSocketException(code=close_code, reason=reason)
    except WebSocketException:
        raise
    except Exception as e:
        logger.error(f"WebSocket auth error: {e}")
        raise WebSocketException(code=1008, reason="Auth error")


def _log_ws_auth_rejection(close_code: int, error: Exception) -> None:
    """Log a token rejection at the severity its fault origin deserves.

    InvalidIdTokenError means Firebase *evaluated* the client-supplied token
    and rejected it for a client-side reason — expired, signed by a key Google
    retired, wrong audience, malformed. The close frame (4001/4004/1008)
    already tells that client what to do; the rejection is the protocol
    working, not a server failure. Logging each attempt at ERROR turned the
    stale-client reconnect population into a top-3 production error
    signature (backend-listen, GCP 2026-08-30/31: ``Token expired`` up to
    ×47/30m and ``Certificate for key id … not found`` ×34/30m for a single
    retired key id), burying real serving faults in the same feed.

    CertificateFetchError is the other fault domain: the server could not
    fetch Google's public certificates, so it could not even evaluate the
    token. That is a server fault and stays at ERROR.

    Failure-Class: FC-request-input-rejection-escapes-as-server-fault — a
    route owns the classification of its own request input; a client-caused
    token rejection must not be indistinguishable from a serving outage in
    error metrics. Close codes are unchanged; only severity is classified.
    """
    if isinstance(error, CertificateFetchError):
        logger.error("WebSocket auth failed: code=%s error=%s", close_code, error)
    else:
        logger.warning("WebSocket auth rejected: code=%s error=%s", close_code, error)


def _get_ws_auth_close(error: Exception) -> 'tuple[int, str]':
    if isinstance(error, RevokedIdTokenError):
        return WS_AUTH_CODE_RELOGIN_REQUIRED, "Token revoked; re-login required"
    if isinstance(error, CertificateFetchError):
        return WS_AUTH_CODE_TOKEN_REFRESH, "Token refresh required"
    if isinstance(error, ExpiredIdTokenError):
        return WS_AUTH_CODE_TOKEN_REFRESH, "Token refresh required"

    message = str(error).lower()
    if 'revoked' in message:
        return WS_AUTH_CODE_RELOGIN_REQUIRED, "Token revoked; re-login required"
    if 'expired' in message or 'certificate' in message:
        return WS_AUTH_CODE_TOKEN_REFRESH, "Token refresh required"
    return 1008, "Invalid authorization token"


async def get_current_user_uid_ws_listen(
    websocket: WebSocket = None,  # pyright: ignore[reportArgumentType]  # FastAPI needs bare WebSocket type for WS injection
    authorization: str = Header(None),
):
    """WebSocket auth for /v4/listen — NO rate limiting.

    Mobile apps reconnect legitimately on network switch / backgrounding,
    so the per-UID rate limiter must not block them.

    Also extracts BYOK headers from the WS upgrade request and validates
    them against Firestore enrollment (BaseHTTPMiddleware doesn't fire for
    WebSocket scope, so this is the shared entry point for WS BYOK).

    **Why async:** Starlette runs sync WS deps in a worker thread via
    ``anyio.to_thread.run_sync``, which copies the context. ContextVar
    mutations inside the sync dep (``set_byok_keys``) are discarded when
    control returns to the async handler, so ``get_byok_key('deepgram')``
    would return None downstream. Running the dep on the event loop keeps
    the mutation in the handler's context; the blocking Firebase and
    Firestore calls are offloaded via ``run_blocking``.
    """
    if websocket is not None:  # pyright: ignore[reportUnnecessaryComparison]  # Direct callers may omit WebSocket.
        from utils.product_telemetry import bind_websocket_telemetry_context

        bind_websocket_telemetry_context(websocket.headers)
    try:
        uid = await run_critical_ws(_verify_ws_auth, authorization, websocket)
    except _WebSocketTokenRejected as error:
        if (
            websocket is not None  # pyright: ignore[reportUnnecessaryComparison]
            and websocket.url.path == '/v4/listen'
            and websocket.headers.get('x-omi-edge-auth-shadow') == '1'
            and 'websocket.http.response' in websocket.scope.get('extensions', {})
        ):
            raise HTTPException(status_code=403, headers={'X-Omi-Edge-Auth-Verdict': 'rejected'}) from error
        raise
    await run_blocking(db_executor, enforce_account_deletion_ws_access, uid)
    if cutover_enforcement_enabled() and websocket is not None:  # pyright: ignore[reportUnnecessaryComparison]
        await run_blocking(
            db_executor,
            enforce_account_cutover_ws_access,
            uid,
            path=websocket.url.path,
            headers=websocket.headers,
        )

    if not directory_routing.routing_off():
        await run_blocking(db_executor, _resolve_request_plane_ws, uid)

    # Extract BYOK headers from the WS upgrade request and validate.
    if websocket is not None:  # pyright: ignore[reportUnnecessaryComparison]  # websocket is None outside WS context
        validated_byok_keys, error = await run_critical_ws(
            validate_byok_websocket_keys, uid, extract_byok_from_websocket(websocket)
        )
        if error:
            raise WebSocketException(code=4003, reason=error)
        set_validated_byok_keys(validated_byok_keys, uid)

    return uid


def get_current_user_uid_ws(
    websocket: WebSocket = None,  # pyright: ignore[reportArgumentType]  # FastAPI needs bare WebSocket type for WS injection
    authorization: str = Header(None),
):
    """WebSocket auth WITH per-UID rate limiting (7s window).

    Use for WebSocket endpoints that need retry-storm protection.
    """
    uid = _verify_ws_auth(authorization, websocket)
    enforce_account_deletion_ws_access(uid)
    if cutover_enforcement_enabled() and websocket is not None:  # pyright: ignore[reportUnnecessaryComparison]
        enforce_account_cutover_ws_access(
            uid,
            path=websocket.url.path,
            headers=websocket.headers,
        )

    _resolve_request_plane_ws(uid)

    # Fail-open on Redis errors to avoid reintroducing handshake crashes
    try:
        if not try_acquire_listen_lock(uid):
            logger.warning(f"WebSocket rate limited uid={uid}")
            raise WebSocketException(code=1008, reason="Rate limited, retry later")
    except WebSocketException:
        raise
    except Exception as e:
        logger.error(f"Rate limit check failed (allowing connection): {e}")

    return uid


def _verify_user_uid_from_ws_message(message: Dict[str, Any], websocket: WebSocket | None = None) -> str:
    """
    Get user uid from WebSocket first-message auth.

    Expected message format: {"type": "auth", "token": "<token>"}

    Returns:
        The user's uid

    Raises:
        ValueError: If message format is invalid
        InvalidIdTokenError: If token is invalid
    """
    if message.get("type") == "websocket.disconnect":
        raise ValueError("Client disconnected")

    text = message.get("text")
    if text is None:
        raise ValueError("Expected JSON auth message")

    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("Invalid JSON")

    auth_data: Dict[str, Any] = cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else {}

    if auth_data.get("type") != "auth":
        raise ValueError("First message must be auth")

    token = auth_data.get("token")
    if not token:
        raise ValueError("Missing token")

    uid = verify_token(token, request=websocket)
    return uid


async def get_current_user_uid_from_ws_message(
    message: Dict[str, Any],
    *,
    websocket: WebSocket | None = None,
) -> str:
    """Authenticate first-message WebSocket clients without blocking the ASGI loop.

    Pass ``websocket`` so account-cutover enforcement can fence product surfaces
    such as ``/v4/web/listen`` the same way header-auth listen does.
    """
    uid = await run_critical_ws(_verify_user_uid_from_ws_message, message, websocket)
    await run_blocking(db_executor, enforce_account_deletion_ws_access, uid)
    if cutover_enforcement_enabled() and websocket is not None:
        await run_blocking(
            db_executor,
            enforce_account_cutover_ws_access,
            uid,
            path=websocket.url.path,
            headers=websocket.headers,
        )
    if not directory_routing.routing_off():
        await run_blocking(db_executor, _resolve_request_plane_ws, uid)
    return uid


cached: Dict[str, Any] = {}

# This in-process rate-limit cache is keyed by "{endpoint}:{ip}", so a stream of distinct client IPs
# would otherwise grow it without bound. Bound the map.
_MAX_RATE_LIMIT_ENTRIES = 100000


def _store_rate_limit(key: str, value: str) -> None:
    cached[key] = value
    if len(cached) > _MAX_RATE_LIMIT_ENTRIES:
        for stale in list(cached)[: len(cached) - _MAX_RATE_LIMIT_ENTRIES]:
            del cached[stale]


def rate_limit_custom(endpoint: str, request: Request, requests_per_window: int, window_seconds: int) -> bool:
    ip = request.client.host if request.client else None
    key = f"rate_limit:{endpoint}:{ip}"

    # Check if the IP is already rate-limited
    current_raw = cached.get(key)
    current: Optional[Dict[str, Any]] = None
    if current_raw:
        try:
            current = cast(Dict[str, Any], json.loads(current_raw))
        except (json.JSONDecodeError, TypeError, KeyError):
            # Corrupt cache entry: fail open by starting a fresh window rather than 500ing the request.
            current = None

    timestamp = 0
    remaining = 0
    if current:
        current_time = int(time.time())
        remaining = current.get("remaining", 0)
        timestamp = current.get("timestamp", 0)

        # Check if the time window has expired
        if current_time - timestamp >= window_seconds:
            # A new window starts with the full quota; the shared decrement below charges
            # this request, matching the first-request branch. Subtracting here too spent
            # one slot twice and left every window after the first one request short.
            remaining = requests_per_window
            timestamp = current_time
        elif remaining == 0:
            raise HTTPException(status_code=429, detail="Too Many Requests")

        remaining -= 1

    else:
        # If no previous data found, start a new time window
        remaining = requests_per_window - 1
        timestamp = int(time.time())

    # Update the rate limit info in the in-process cache
    _store_rate_limit(key, json.dumps({"timestamp": timestamp, "remaining": remaining}))

    return True


# Dependency to enforce custom rate limiting for specific endpoints
def rate_limit_dependency(
    endpoint: str = "", requests_per_window: int = 60, window_seconds: int = 60
) -> Callable[[Request], bool]:
    def rate_limit(request: Request) -> bool:
        return rate_limit_custom(endpoint, request, requests_per_window, window_seconds)

    return rate_limit


def _enforce_rate_limit(
    key: str, policy_name: str, *, fail_closed: bool = False, refundable: bool = False
) -> int | None:
    """Shared rate limit enforcement. Raises HTTPException(429) or logs in shadow mode.

    One Redis round-trip per call (Lua script). Fail-open on Redis errors.
    """
    max_requests, window = get_effective_limit(policy_name)
    expires_at_ms = None
    try:
        if refundable:
            from database.redis_db import reserve_rate_limit_slot

            allowed, retry_after, expires_at_ms = reserve_rate_limit_slot(key, policy_name, max_requests, window)
        else:
            allowed, _remaining, retry_after = check_rate_limit(key, policy_name, max_requests, window)
    except redis_pkg.exceptions.RedisError as e:  # type: ignore[reportAttributeAccessIssue]  # redis pkg exposes exceptions at runtime
        logger.error(f"Rate limit Redis error policy={policy_name} key={key}: {e}")
        if fail_closed:
            raise tag_raise_site(
                HTTPException(status_code=503, detail="Rate limiter unavailable"), 'rate_limiter_unavailable'
            )
        return None

    if not allowed:
        if RATE_LIMIT_SHADOW:
            logger.warning(f"[shadow] rate_limit_exceeded policy={policy_name} key={key} retry_after={retry_after}")
            return None
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded. Try again in {retry_after}s.",
            headers={
                "X-RateLimit-Limit": str(max_requests),
                "X-RateLimit-Remaining": "0",
                "Retry-After": str(retry_after),
            },
        )
    return expires_at_ms


def rate_limit_key_for_context(auth_context: Any) -> str:
    """Return the narrowest stable rate-limit subject for an auth context."""
    app_id = getattr(auth_context, 'app_id', None)
    key_id = getattr(auth_context, 'key_id', None)
    uid = getattr(auth_context, 'uid', None)
    if app_id and key_id:
        return f"app:{app_id}:key:{key_id}"
    if app_id or key_id:
        raise HTTPException(status_code=403, detail="Missing API key identity")
    if uid:
        return str(uid)
    raise HTTPException(status_code=401, detail="Authenticated subject missing")


def check_api_key_rate_limit(
    *,
    prefix: str,
    uid: str,
    app_id: Optional[str],
    key_id: Optional[str],
    policy_name: str,
) -> None:
    if not key_id:
        raise HTTPException(status_code=403, detail="Missing API key identity")
    key = f"{prefix}:{uid}:{app_id or 'unknown_app'}:{key_id}"
    _enforce_rate_limit(key, policy_name, fail_closed=True)


def with_rate_limit(
    auth_dependency: Callable[..., Any], policy_name: str, *, fail_closed: bool = False
) -> Callable[..., Any]:
    """Wrap an auth dependency with per-UID rate limiting.

    After auth succeeds, checks the rate limit for that UID.
    One Redis call per request. Fail-open on Redis errors for first-party user paths.

    Args:
        auth_dependency: FastAPI dependency that returns a UID string.
        policy_name: Key in RATE_POLICIES (utils/rate_limit_config.py).
        fail_closed: Reject requests when Redis is unavailable (default: False).
    """
    if policy_name not in RATE_POLICIES:
        raise ValueError(f"Unknown rate limit policy: {policy_name}")

    async def dependency(uid: str = Depends(auth_dependency)) -> str:
        try:
            await await_within_request_deadline(
                lambda: run_blocking(critical_executor, _enforce_rate_limit, uid, policy_name, fail_closed=fail_closed)
            )
        except ExecutorSaturatedError as error:
            raise _executor_saturated_http_exception(error) from error
        except RequestDeadlineExceeded as error:
            raise _auth_deadline_exceeded_exception() from error
        return uid

    return dependency


def with_rate_limit_context(auth_context_dependency: Callable[..., Any], policy_name: str) -> Callable[..., Any]:
    """Wrap a context-returning auth dependency with per-subject rate limiting.

    After auth succeeds, checks the rate limit for app/key identity when present,
    falling back to UID for first-party or legacy auth contexts.
    One Redis call per request. Fail-closed on Redis errors for API-key paths.

    Args:
        auth_context_dependency: FastAPI dependency that returns an auth context
            object with a ``uid`` attribute (e.g. ProductAuthorizationContext).
        policy_name: Key in RATE_POLICIES (utils/rate_limit_config.py).
    """
    if policy_name not in RATE_POLICIES:
        raise ValueError(f"Unknown rate limit policy: {policy_name}")

    async def dependency(auth_context: Any = Depends(auth_context_dependency)) -> Any:
        key = rate_limit_key_for_context(auth_context)
        try:
            await run_blocking(critical_executor, _enforce_rate_limit, key, policy_name, fail_closed=True)
        except ExecutorSaturatedError as error:
            raise _executor_saturated_http_exception(error) from error
        return auth_context

    return dependency


def check_rate_limit_context(auth_context: Any, policy_name: str) -> None:
    """Check rate limit inline for an already-authenticated context."""
    _enforce_rate_limit(rate_limit_key_for_context(auth_context), policy_name, fail_closed=True)


def check_rate_limit_inline(key: str, policy_name: str) -> None:
    """Check rate limit inline (for endpoints with custom auth).

    Use when auth is not a standard Depends() pattern (e.g., MCP, integration).
    """
    _enforce_rate_limit(key, policy_name)


def reserve_rate_limit_inline(key: str, policy_name: str) -> int | None:
    """Return a refundable bucket expiry only when a slot was reserved."""
    return _enforce_rate_limit(key, policy_name, refundable=True)


F = TypeVar("F", bound=Callable[..., Any])


def timeit(func: F) -> F:
    """
    Decorator for measuring function's running time.
    """

    def measure_time(*args: Any, **kw: Any) -> Any:
        start_time = time.time()
        result = func(*args, **kw)
        logger.info("Processing time of %s(): %.2f seconds." % (func.__qualname__, time.time() - start_time))
        return result

    return cast(F, measure_time)


def delete_account(uid: str) -> Dict[str, str]:
    auth.delete_user(uid)  # type: ignore[reportUnknownMemberType]  # firebase_admin auth untyped
    return {"message": "User deleted"}
