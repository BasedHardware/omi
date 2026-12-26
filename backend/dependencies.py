import asyncio
from config import directory_routing
import logging
from typing import Awaitable, Callable, List, Optional

from fastapi import Depends, HTTPException, Request, Response, Security
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth

import database.mcp_api_key as mcp_api_key_db
import database.dev_api_key as dev_api_key_db
from utils.api_key_families import (
    DEV_FAMILY,
    MCP_FAMILY,
    wrong_key_family_detail,
    malformed_api_key_detail,
    unknown_api_key_detail,
)
from utils.executors import ExecutorSaturatedError, critical_executor, db_executor, run_blocking
from utils.ladder_v1 import enforce_daily_cap
from utils.mcp_key_telemetry import schedule_mcp_key_first_used
from utils import feature_activity
from config.on_demand_gates import MCP
from config import ladder_v1 as ladder_policy
from utils.log_sanitizer import sanitize
from utils.observability.api_keys import record_api_key_repairs
from utils.memory.product_authorization import ProductAuthorizationContext
from utils.mcp_memories import (
    McpVerifiedAuth,
    build_mcp_default_memory_read_context,
    build_mcp_default_memory_write_context,
)
from utils.other import endpoints as auth_endpoints
from utils.other.list_budget import list_read_budget_for_request
from utils.scopes import Scopes, has_scope

logger = logging.getLogger(__name__)

bearer_scheme = HTTPBearer()

check_api_key_rate_limit = auth_endpoints.check_api_key_rate_limit


def enforce_account_deletion_http_access(uid: str) -> None:
    """Keep transport enforcement behind a call-time module boundary."""
    auth_endpoints.enforce_account_deletion_http_access(uid)


async def _enforce_account_deletion_access(uid: str) -> None:
    await run_blocking(db_executor, enforce_account_deletion_http_access, uid)


def _enforce_cutover_http_if_request(uid: str, request: Request | None) -> None:
    """Apply cutover fencing when FastAPI injected a Request (MCP/API-key lanes)."""
    if request is None or not auth_endpoints.cutover_enforcement_enabled():
        return
    auth_endpoints.enforce_account_cutover_http_access(
        uid,
        method=request.method,
        path=request.url.path,
        headers=request.headers,
    )


async def _enforce_cutover_access(uid: str, request: Request | None) -> None:
    await run_blocking(db_executor, _enforce_cutover_http_if_request, uid, request)


async def get_current_user_id(
    credentials: HTTPAuthorizationCredentials = Security(bearer_scheme),
    request: Request = None,  # pyright: ignore[reportArgumentType]
) -> str:
    if not credentials:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        id_token = credentials.credentials
        decoded_token = await run_blocking(critical_executor, auth.verify_id_token, id_token)
    except ExecutorSaturatedError as error:
        raise HTTPException(
            status_code=503,
            detail='Authentication temporarily unavailable. Try again shortly.',
            headers={'Retry-After': '1'},
        ) from error
    except Exception as e:
        logger.error(f"Error verifying Firebase ID token: {e}")
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")
    uid = decoded_token["uid"]
    await _enforce_account_deletion_access(uid)
    await _enforce_cutover_access(uid, request)
    if not directory_routing.routing_off():
        await run_blocking(db_executor, auth_endpoints._resolve_request_plane_or_503, uid, request=request)
    return uid


api_key_header = APIKeyHeader(name="Authorization", auto_error=False)


async def get_uid_from_mcp_api_key(
    api_key: str = Security(api_key_header),
    request: Request = None,  # pyright: ignore[reportArgumentType]
    response: Response = None,  # pyright: ignore[reportArgumentType]
) -> str:
    if not api_key or not api_key.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'",
        )

    token = api_key[7:]
    mismatch = wrong_key_family_detail(token, MCP_FAMILY)
    if mismatch:
        raise HTTPException(status_code=401, detail=mismatch)
    malformed = malformed_api_key_detail(token, MCP_FAMILY)
    if malformed:
        raise HTTPException(status_code=401, detail=malformed)
    auth_result = await run_blocking(db_executor, mcp_api_key_db.get_api_key_auth_result, token)
    record_api_key_repairs(key_kind="mcp", operation="auth", repairs=auth_result.repairs, log=logger)
    user_data = auth_result.context
    if not user_data:
        raise HTTPException(status_code=401, detail=unknown_api_key_detail(MCP_FAMILY))
    schedule_mcp_key_first_used(user_data)
    user_id = user_data["user_id"]
    await _enforce_account_deletion_access(user_id)
    await _enforce_cutover_access(user_id, request)
    if not directory_routing.routing_off():
        await run_blocking(db_executor, auth_endpoints._resolve_request_plane_or_503, user_id, request=request)
    await _enforce_ladder_api(user_id, response)
    await _check_api_key_rate_limit_async(
        prefix="mcp",
        uid=user_id,
        app_id=user_data.get("app_id"),
        key_id=user_data.get("key_id"),
        policy_name="mcp:read",
    )
    return user_id


async def get_mcp_api_key_auth(
    api_key: str = Security(api_key_header),
    request: Request = None,  # pyright: ignore[reportArgumentType]
    response: Response = None,  # pyright: ignore[reportArgumentType]
) -> "ApiKeyAuth":
    """Extract uid plus persisted MCP app/key/scope context from an MCP API key.

    Existing uid-only MCP auth remains available through get_uid_from_mcp_api_key.
    Missing scopes/app_id/key_id are preserved as missing values so memory memory
    authorization fails closed instead of inferring advertised MCP tool scopes.
    """
    if not api_key or not api_key.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'",
        )

    token = api_key[7:]
    mismatch = wrong_key_family_detail(token, MCP_FAMILY)
    if mismatch:
        raise HTTPException(status_code=401, detail=mismatch)
    malformed = malformed_api_key_detail(token, MCP_FAMILY)
    if malformed:
        raise HTTPException(status_code=401, detail=malformed)
    auth_result = await run_blocking(db_executor, mcp_api_key_db.get_api_key_auth_result, token)
    record_api_key_repairs(key_kind="mcp", operation="auth", repairs=auth_result.repairs, log=logger)
    user_data = auth_result.context
    if not user_data:
        raise HTTPException(status_code=401, detail=unknown_api_key_detail(MCP_FAMILY))
    schedule_mcp_key_first_used(user_data)

    await _enforce_account_deletion_access(user_data["user_id"])
    await _enforce_cutover_access(user_data["user_id"], request)
    if not directory_routing.routing_off():
        await run_blocking(
            db_executor, auth_endpoints._resolve_request_plane_or_503, user_data["user_id"], request=request
        )
    await _enforce_ladder_api(user_data["user_id"], response)
    # Every REST /v1/mcp/* route authenticates here; the memory gate's MCP marker (config.on_demand_gates).
    feature_activity.note(user_data["user_id"], MCP)

    return ApiKeyAuth(
        uid=user_data["user_id"],
        scopes=user_data.get("scopes"),
        app_id=user_data.get("app_id"),
        key_id=user_data.get("key_id"),
    )


def require_mcp_scope_auth(required_scope: str) -> Callable[..., Awaitable["ApiKeyAuth"]]:
    """Build an ApiKeyAuth dependency using the hosted registry's scope requirement.

    Validate the verified credential context without normalizing its scopes here.
    Raw-key full-access normalization remains the authentication layer's policy.
    Keep the existing aggregate MCP read budget on reads and writes; route-level
    write budgets still compose after this dependency succeeds.
    """

    async def dependency(auth: "ApiKeyAuth" = Depends(get_mcp_api_key_auth)) -> "ApiKeyAuth":
        if not has_scope(auth.scopes, required_scope):
            raise HTTPException(status_code=403, detail=f"Insufficient permissions. Required scope: {required_scope}")
        await _check_api_key_rate_limit_async(
            prefix="mcp",
            uid=auth.uid,
            app_id=auth.app_id,
            key_id=auth.key_id,
            policy_name="mcp:read",
        )
        return auth

    dependency.__name__ = f"get_auth_with_mcp_{required_scope.replace('.', '_')}"
    return dependency


def require_mcp_scope(
    required_scope: str, *, auth_timeout_route: Optional[str] = None
) -> Callable[..., Awaitable[str]]:
    """Build a UID dependency using the hosted registry's scope requirement.

    Validate the verified credential context without normalizing its scopes here.
    Raw-key full-access normalization remains the authentication layer's policy.
    Keep the existing aggregate MCP read budget on reads and writes; route-level
    write budgets still compose after this dependency succeeds. ``auth_timeout_route``
    bounds the complete auth and scope phase against that route's request deadline.
    """

    async def authorize(auth: "ApiKeyAuth") -> str:
        if not has_scope(auth.scopes, required_scope):
            raise HTTPException(status_code=403, detail=f"Insufficient permissions. Required scope: {required_scope}")
        await _check_api_key_rate_limit_async(
            prefix="mcp",
            uid=auth.uid,
            app_id=auth.app_id,
            key_id=auth.key_id,
            policy_name="mcp:read",
        )
        return auth.uid

    if auth_timeout_route is None:

        async def dependency(auth: "ApiKeyAuth" = Depends(get_mcp_api_key_auth)) -> str:
            return await authorize(auth)

    else:

        async def dependency(
            request: Request,
            response: Response,
            api_key: str = Security(api_key_header),
        ) -> str:
            budget = list_read_budget_for_request(request, route=auth_timeout_route)

            async def authenticate_and_authorize() -> str:
                auth = await get_mcp_api_key_auth(api_key=api_key, request=request, response=response)
                return await authorize(auth)

            try:
                return await asyncio.wait_for(authenticate_and_authorize(), timeout=budget.remaining_seconds)
            except asyncio.TimeoutError as error:
                raise HTTPException(
                    status_code=503,
                    detail="Authentication temporarily unavailable. Try again shortly.",
                    headers={"Retry-After": "1"},
                ) from error

    suffix = f"_{auth_timeout_route}" if auth_timeout_route else ""
    dependency.__name__ = f"get_uid_with_mcp_{required_scope.replace('.', '_')}{suffix}"
    dependency.required_scope = required_scope
    return dependency


async def get_mcp_memory_default_memory_read_context(
    auth: "ApiKeyAuth" = Depends(get_mcp_api_key_auth),
) -> ProductAuthorizationContext:
    if not has_scope(auth.scopes, 'memories.read'):
        raise HTTPException(status_code=403, detail="Insufficient permissions. Required scope: memories.read")
    if not auth.app_id or not auth.key_id:
        raise HTTPException(status_code=403, detail="Missing MCP API app/key identity for memory memory authorization")
    await _check_api_key_rate_limit_async(
        prefix="mcp",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="mcp:memories_read",
    )
    return build_mcp_default_memory_read_context(
        McpVerifiedAuth(
            uid=auth.uid,
            app_id=auth.app_id,
            key_id=auth.key_id,
            scopes=tuple(auth.scopes or ()),
        )
    )


async def get_mcp_memory_default_memory_write_context(
    auth: "ApiKeyAuth" = Depends(get_mcp_api_key_auth),
) -> ProductAuthorizationContext:
    """Authenticate an MCP key and build the memory write authorization context.

    Requires a persisted ``memories.write`` scope so legacy/read-only MCP keys
    cannot mutate canonical memories. Missing app/key identity fails closed; the
    shared grant seam enforces the persisted ``write`` capability separately.
    """
    if not has_scope(auth.scopes, 'memories.write'):
        raise HTTPException(status_code=403, detail="Insufficient permissions. Required scope: memories.write")
    if not auth.app_id or not auth.key_id:
        raise HTTPException(status_code=403, detail="Missing MCP API app/key identity for memory memory authorization")
    await _check_api_key_rate_limit_async(
        prefix="mcp",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="mcp:memories_write",
    )
    return build_mcp_default_memory_write_context(
        McpVerifiedAuth(
            uid=auth.uid,
            app_id=auth.app_id,
            key_id=auth.key_id,
            scopes=tuple(auth.scopes or ()),
        )
    )


# Data structure to return from auth
class ApiKeyAuth:
    def __init__(
        self,
        uid: str,
        scopes: Optional[List[str]],
        app_id: Optional[str] = None,
        key_id: Optional[str] = None,
    ):
        self.uid = uid
        self.scopes = scopes
        self.app_id = app_id
        self.key_id = key_id


async def get_api_key_auth(
    api_key: str = Security(api_key_header),
    request: Request = None,  # pyright: ignore[reportArgumentType]
    response: Response = None,  # pyright: ignore[reportArgumentType]
) -> ApiKeyAuth:
    """Extract user ID and scopes from API key"""
    if not api_key or not api_key.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'",
        )

    token = api_key[7:]
    mismatch = wrong_key_family_detail(token, DEV_FAMILY)
    if mismatch:
        raise HTTPException(status_code=401, detail=mismatch)
    malformed = malformed_api_key_detail(token, DEV_FAMILY)
    if malformed:
        raise HTTPException(status_code=401, detail=malformed)
    auth_result = await run_blocking(db_executor, dev_api_key_db.get_api_key_auth_result, token)
    record_api_key_repairs(key_kind="dev", operation="auth", repairs=auth_result.repairs, log=logger)
    user_data = auth_result.context

    if not user_data:
        raise HTTPException(status_code=401, detail=unknown_api_key_detail(DEV_FAMILY))

    await _enforce_account_deletion_access(user_data["user_id"])
    await _enforce_cutover_access(user_data["user_id"], request)
    if not directory_routing.routing_off():
        await run_blocking(
            db_executor, auth_endpoints._resolve_request_plane_or_503, user_data["user_id"], request=request
        )
    await _enforce_ladder_api(user_data["user_id"], response)

    return ApiKeyAuth(
        uid=user_data["user_id"],
        scopes=user_data.get("scopes"),
        app_id=user_data.get("app_id"),
        key_id=user_data.get("key_id"),
    )


# Scope-specific dependencies
def _log_dev_api_rate_limit_failure(
    *,
    request: Optional[Request],
    auth: ApiKeyAuth,
    policy_name: str,
    status_code: int,
):
    path = request.url.path if request else 'unknown_path'
    remote_ip = request.client.host if request and request.client else None
    user_agent = sanitize(request.headers.get('user-agent')) if request else None
    logger.warning(
        "developer_api_rate_limit_failure policy=%s status=%s path=%s uid=%s app_id=%s key_id=%s remote_ip=%s user_agent=%s",
        policy_name,
        status_code,
        path,
        auth.uid,
        auth.app_id or 'unknown_app',
        auth.key_id or 'unknown_key',
        remote_ip,
        user_agent,
    )


def _check_dev_api_key_rate_limit(
    *,
    request: Optional[Request],
    auth: ApiKeyAuth,
    policy_name: str,
):
    try:
        check_api_key_rate_limit(
            prefix="dev",
            uid=auth.uid,
            app_id=auth.app_id,
            key_id=auth.key_id,
            policy_name=policy_name,
        )
    except HTTPException as exc:
        _log_dev_api_rate_limit_failure(
            request=request,
            auth=auth,
            policy_name=policy_name,
            status_code=exc.status_code,
        )
        raise


async def _check_api_key_rate_limit_async(
    *,
    prefix: str,
    uid: str,
    app_id: Optional[str],
    key_id: Optional[str],
    policy_name: str,
) -> None:
    await run_blocking(
        critical_executor,
        check_api_key_rate_limit,
        prefix=prefix,
        uid=uid,
        app_id=app_id,
        key_id=key_id,
        policy_name=policy_name,
    )


async def check_developer_api_key_rate_limit(
    *,
    request: Optional[Request],
    auth: ApiKeyAuth,
    policy_name: str,
) -> None:
    await run_blocking(
        critical_executor,
        _check_dev_api_key_rate_limit,
        request=request,
        auth=auth,
        policy_name=policy_name,
    )


def _require_conversations_read_scope(auth: ApiKeyAuth):
    if not has_scope(auth.scopes, Scopes.CONVERSATIONS_READ):
        raise HTTPException(
            status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.CONVERSATIONS_READ}"
        )


async def _check_conversation_read_budgets_async(
    *,
    request: Optional[Request],
    auth: ApiKeyAuth,
    route_policy_name: str,
) -> None:
    """Charge a conversation read against the shared ceiling, then its per-route budget.

    The shared ceiling is checked first so sustained polling is rejected on the
    aggregate budget regardless of which read route it targets. Without it, adding a
    per-route policy would hand each key a fresh bucket and raise the total number of
    conversation reads it can make -- the opposite of what these limits are for.
    """
    await check_developer_api_key_rate_limit(request=request, auth=auth, policy_name="dev:conversation_reads_total")
    await check_developer_api_key_rate_limit(request=request, auth=auth, policy_name=route_policy_name)


async def get_auth_with_conversations_read(
    auth: ApiKeyAuth = Depends(get_api_key_auth),
    request: Request = None,
) -> ApiKeyAuth:
    _require_conversations_read_scope(auth)
    await _check_conversation_read_budgets_async(request=request, auth=auth, route_policy_name="dev:conversations_read")
    return auth


async def get_auth_with_conversation_detail_read(
    auth: ApiKeyAuth = Depends(get_api_key_auth),
    request: Request = None,
) -> ApiKeyAuth:
    _require_conversations_read_scope(auth)
    await _check_conversation_read_budgets_async(
        request=request, auth=auth, route_policy_name="dev:conversation_detail_read"
    )
    return auth


async def get_uid_with_conversations_read(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> str:
    await get_auth_with_conversations_read(auth)
    return auth.uid


async def get_uid_with_conversations_read_ask(
    auth: ApiKeyAuth = Depends(get_api_key_auth),
    request: Request = None,
) -> str:
    """conversations:read plus the tighter dev:ask budget for the billable RAG endpoint.

    POST /v1/dev/user/ask invokes an LLM (qa_rag) per call, so it carries its own low
    per-key hourly cap rather than riding the cheap dev:conversations_read list limit —
    a leaked or overused key can't turn it into an unbounded billable endpoint.
    """
    _require_conversations_read_scope(auth)
    await check_developer_api_key_rate_limit(request=request, auth=auth, policy_name="dev:ask")
    return auth.uid


def check_conversation_transcript_read_limit(
    auth: ApiKeyAuth,
    request: Optional[Request] = None,
):
    _require_conversations_read_scope(auth)
    _check_dev_api_key_rate_limit(request=request, auth=auth, policy_name="dev:conversation_transcript_read")


async def get_auth_with_conversations_write(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> ApiKeyAuth:
    if not has_scope(auth.scopes, Scopes.CONVERSATIONS_WRITE):
        raise HTTPException(
            status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.CONVERSATIONS_WRITE}"
        )
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="dev:conversations",
    )
    return auth


async def get_uid_with_conversations_write(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> str:
    await get_auth_with_conversations_write(auth)
    return auth.uid


async def get_auth_for_conversation_delete(
    cascade: bool = False,
    auth: ApiKeyAuth = Depends(get_auth_with_conversations_write),
) -> ApiKeyAuth:
    if cascade:
        write_context = get_developer_memory_default_memory_write_auth_context(auth)
        await get_developer_memory_default_memory_write_context(write_context)
    return auth


async def get_uid_with_conversations_from_segments_write(
    auth: ApiKeyAuth = Depends(get_auth_with_conversations_write),
    request: Request = None,
) -> str:
    """conversations:write plus the dedicated from-segments budget for the dev route.

    POST /v1/dev/user/conversations/from-segments mirrors the first-party
    route's dedicated conversations:from-segments policy (30/hour) on top of
    the shared dev:conversations write ceiling — the same shared-plus-per-route
    composition as _check_conversation_read_budgets_async, so per-route tuning
    can never raise the aggregate conversation-write limit. Failure logging
    includes remote IP and user agent: this route is a scripted-abuse target.
    """
    await check_developer_api_key_rate_limit(
        request=request,
        auth=auth,
        policy_name="dev:conversations_from_segments",
    )
    return auth.uid


async def get_auth_with_memories_read(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> ApiKeyAuth:
    if not has_scope(auth.scopes, Scopes.MEMORIES_READ):
        raise HTTPException(status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.MEMORIES_READ}")
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="dev:memories_read",
    )
    return auth


async def get_uid_with_memories_read(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> str:
    await get_auth_with_memories_read(auth)
    return auth.uid


async def get_auth_with_memories_write(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> ApiKeyAuth:
    if not has_scope(auth.scopes, Scopes.MEMORIES_WRITE):
        raise HTTPException(
            status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.MEMORIES_WRITE}"
        )
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="dev:memories",
    )
    return auth


async def get_uid_with_memories_write(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> str:
    await get_auth_with_memories_write(auth)
    return auth.uid


async def get_auth_with_action_items_read(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> ApiKeyAuth:
    if not has_scope(auth.scopes, Scopes.ACTION_ITEMS_READ):
        raise HTTPException(
            status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.ACTION_ITEMS_READ}"
        )
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="dev:action_items_read",
    )
    return auth


async def get_uid_with_action_items_read(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> str:
    await get_auth_with_action_items_read(auth)
    return auth.uid


async def get_auth_with_action_items_write(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> ApiKeyAuth:
    if not has_scope(auth.scopes, Scopes.ACTION_ITEMS_WRITE):
        raise HTTPException(
            status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.ACTION_ITEMS_WRITE}"
        )
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="dev:action_items_write",
    )
    return auth


async def get_uid_with_action_items_write(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> str:
    await get_auth_with_action_items_write(auth)
    return auth.uid


async def get_auth_with_goals_read(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> ApiKeyAuth:
    if not has_scope(auth.scopes, Scopes.GOALS_READ):
        raise HTTPException(status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.GOALS_READ}")
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="dev:goals_read",
    )
    return auth


async def get_uid_with_goals_read(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> str:
    await get_auth_with_goals_read(auth)
    return auth.uid


async def get_auth_with_goals_write(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> ApiKeyAuth:
    if not has_scope(auth.scopes, Scopes.GOALS_WRITE):
        raise HTTPException(status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.GOALS_WRITE}")
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="dev:goals_write",
    )
    return auth


async def get_uid_with_goals_write(auth: ApiKeyAuth = Depends(get_api_key_auth)) -> str:
    await get_auth_with_goals_write(auth)
    return auth.uid


DEVELOPER_TO_MEMORY_SCOPES = {
    Scopes.MEMORIES_READ: 'memories.read',
    Scopes.MEMORIES_WRITE: 'memories.write',
}


def _memory_memory_scopes_from_developer_scopes(scopes: Optional[List[str]]) -> tuple[str, ...]:
    return tuple(
        memory_scope
        for developer_scope, memory_scope in DEVELOPER_TO_MEMORY_SCOPES.items()
        if has_scope(scopes, developer_scope)
    )


def build_developer_default_memory_read_context(auth: ApiKeyAuth) -> Optional[ProductAuthorizationContext]:
    """Build a default-read memory authorization context when the key carries memories:read and app/key identity."""
    if not has_scope(auth.scopes, Scopes.MEMORIES_READ):
        return None
    if not auth.app_id or not auth.key_id:
        return None
    return ProductAuthorizationContext(
        uid=auth.uid,
        consumer='developer_api',
        surface='developer_default_memory_read',
        app_id=auth.app_id,
        key_id=auth.key_id,
        scopes=_memory_memory_scopes_from_developer_scopes(auth.scopes),
    )


async def get_developer_memory_default_memory_read_context(
    auth: ApiKeyAuth = Depends(get_api_key_auth),
) -> ProductAuthorizationContext:
    if not has_scope(auth.scopes, Scopes.MEMORIES_READ):
        raise HTTPException(status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.MEMORIES_READ}")
    if not auth.app_id or not auth.key_id:
        raise HTTPException(
            status_code=403, detail="Missing Developer API app/key identity for memory memory authorization"
        )
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth.uid,
        app_id=auth.app_id,
        key_id=auth.key_id,
        policy_name="dev:memories_read",
    )
    return ProductAuthorizationContext(
        uid=auth.uid,
        consumer='developer_api',
        surface='developer_default_memory_read',
        app_id=auth.app_id,
        key_id=auth.key_id,
        scopes=_memory_memory_scopes_from_developer_scopes(auth.scopes),
    )


def get_developer_memory_default_memory_write_auth_context(
    auth: ApiKeyAuth = Depends(get_api_key_auth),
) -> ProductAuthorizationContext:
    if not has_scope(auth.scopes, Scopes.MEMORIES_WRITE):
        raise HTTPException(
            status_code=403, detail=f"Insufficient permissions. Required scope: {Scopes.MEMORIES_WRITE}"
        )
    if not auth.app_id or not auth.key_id:
        raise HTTPException(
            status_code=403, detail="Missing Developer API app/key identity for memory memory authorization"
        )
    return ProductAuthorizationContext(
        uid=auth.uid,
        consumer='developer_api',
        surface='developer_default_memory_write',
        app_id=auth.app_id,
        key_id=auth.key_id,
        scopes=_memory_memory_scopes_from_developer_scopes(auth.scopes),
    )


async def get_developer_memory_default_memory_write_context(
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_write_auth_context),
) -> ProductAuthorizationContext:
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth_context.uid,
        app_id=auth_context.app_id,
        key_id=auth_context.key_id,
        policy_name="dev:memories",
    )
    return auth_context


async def get_developer_memory_default_memory_create_context(
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_write_context),
) -> ProductAuthorizationContext:
    """POST-only memory-create context: shared hourly ceiling plus burst cap.

    The per-minute ``dev:memories_write_burst`` ceiling exists to stop scripted
    create bursts (the 2026-09-11 69/min shape), so it must ride only the POST
    create route — PATCH/DELETE share the hourly write context and must not
    drain a POST-specific bucket.
    """
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth_context.uid,
        app_id=auth_context.app_id,
        key_id=auth_context.key_id,
        policy_name="dev:memories_write_burst",
    )
    return auth_context


async def get_developer_memory_default_memory_batch_write_context(
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_write_auth_context),
) -> ProductAuthorizationContext:
    await _check_api_key_rate_limit_async(
        prefix="dev",
        uid=auth_context.uid,
        app_id=auth_context.app_id,
        key_id=auth_context.key_id,
        policy_name="dev:memories_batch",
    )
    return auth_context


async def _enforce_ladder_api(uid: str, response: Response | None) -> None:
    # MCP and developer API traffic is bounded by the daily request count and,
    # once wired, the per-request read limit. It does not draw the monthly
    # usage budget.
    daily = None
    if ladder_policy.mcp_daily_caps_enabled():
        daily = await run_blocking(db_executor, enforce_daily_cap, uid)
    if daily is not None and response is not None:
        response.headers['X-Omi-Usage-State'] = daily['state']
        response.headers['X-Omi-Usage-Reset-At'] = str(daily['reset_at'])
        if daily['state'] == 'nudge':
            response.headers['X-Omi-Storefront-Trigger'] = 'mcp_daily_cap'
