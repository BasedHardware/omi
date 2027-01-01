import re
import uuid
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, cast

from google.api_core.exceptions import NotFound
from google.cloud import firestore

import database.redis_db as redis_db
import database.api_key_cache as api_key_cache
from database.mcp_auth_read import mcp_auth_client, mcp_auth_rpc_options, mcp_auth_stream
from database._client import get_firestore_client
import database.lead_agent as lead_agent_db
from database.lead_agent import voice_inbox_summary
from database.api_key_metadata import (
    MCP_API_KEY_AUTH_CONTEXT_VERSION,
    ApiKeyAuthLookupResult,
    ApiKeyAuthRepair,
    ApiKeyCacheReadMode,
    ApiKeyMetadataRepair,
    ApiKeyRevocationUnavailableError,
    ApiKeyValidationError,
    coerce_utc_datetime,
    api_key_scopes_need_repair,
    api_key_auth_user_id,
    contains_raw_api_key,
    is_valid_api_key_hash,
    normalize_api_key_app_id,
    project_api_key_metadata,
    valid_api_key_app_id,
)
from models.mcp_api_key import McpApiKey
from utils.mcp_api_keys import generate_api_key, hash_api_key
from config.mcp_agents import (
    agent_for_key_name,
    bounded_agent,
    is_same_app_agent,
    key_supports_voice_inbox,
)
from utils.mcp_scopes import (
    MCP_APP_KEY_MEMORY_GRANTS_DOC_ID,
    MCP_DEFAULT_APP_ID,
    MCP_FULL_ACCESS_SCOPES as MCP_FULL_ACCESS_SCOPES,
    MCP_SUPPORTED_SCOPES,
    MCP_MEMORY_CONTROL_COLLECTION,
    MCP_MEMORY_GRANT_SCOPES,
    LEGACY_READ_SCOPES,
    effective_mcp_key_scopes,
    normalize_mcp_scopes,
    validate_mcp_scopes,
)

logger = logging.getLogger(__name__)

_MCP_API_KEY_PATTERN = re.compile(r"omi_mcp_[0-9a-f]{32}")
MCP_EXPLICIT_SCOPES_FIELD = "explicit_scopes"
MCP_UNCLAIMED_EXPIRES_AT_FIELD = "unclaimed_expires_at"
MCP_UNCLAIMED_TTL_MIN_SECONDS = 300
MCP_UNCLAIMED_TTL_MAX_SECONDS = 24 * 60 * 60


def _is_expired_unclaimed_key(data: Mapping[str, Any], *, now: Optional[datetime] = None) -> bool:
    """True when a key was minted with an unclaimed TTL and expired before its first auth."""
    if data.get("last_used_at") is not None:
        return False
    expires_at = coerce_utc_datetime(data.get(MCP_UNCLAIMED_EXPIRES_AT_FIELD))
    if expires_at is None:
        return False
    return (now or datetime.now(timezone.utc)) >= expires_at


def _db() -> Any:
    return get_firestore_client()


def _has_explicit_mcp_scopes(data: Dict[str, Any]) -> bool:
    return data.get(MCP_EXPLICIT_SCOPES_FIELD) is True


def _memory_grant_spec(scopes: Optional[Sequence[str]] = None) -> tuple[list[str], bool, bool]:
    effective = set(MCP_MEMORY_GRANT_SCOPES if scopes is None else scopes)
    default_read = "memories.read" in effective
    write = "memories.write" in effective
    grant_scopes = [scope for scope in MCP_MEMORY_GRANT_SCOPES if scope in effective]
    return grant_scopes, default_read, write


def _seed_mcp_memory_grant(
    user_id: str,
    key_id: str,
    app_id: str = MCP_DEFAULT_APP_ID,
    firestore_client: Any = None,
    batch: Any = None,
    *,
    scopes: Optional[Sequence[str]] = None,
) -> None:
    grant_scopes, default_read, write = _memory_grant_spec(scopes)
    if scopes is not None and not grant_scopes and batch is None:
        return
    firestore_client = firestore_client or _db()
    grant_ref = (
        firestore_client.collection("users")
        .document(user_id)
        .collection(MCP_MEMORY_CONTROL_COLLECTION)
        .document(MCP_APP_KEY_MEMORY_GRANTS_DOC_ID)
    )
    payload = {
        "grants": {
            "mcp": {
                "apps": {
                    app_id: {
                        "keys": {
                            key_id: {
                                "enabled": True,
                                "scopes": grant_scopes,
                                "default_read": default_read,
                                "archive_read": False,
                                "write": write,
                            }
                        }
                    }
                }
            }
        },
        "updated_at": datetime.now(timezone.utc),
    }
    if batch is None:
        grant_ref.set(payload, merge=True)
    else:
        batch.set(grant_ref, payload, merge=True)


def _ensure_mcp_memory_grant(
    user_id: str,
    key_id: str,
    app_id: str,
    firestore_client: Any,
    batch: Any,
    *,
    key_scopes: Optional[Sequence[str]] = None,
) -> bool:
    expected_scopes, expected_default_read, expected_write = _memory_grant_spec(key_scopes)
    grant_ref = (
        firestore_client.collection("users")
        .document(user_id)
        .collection(MCP_MEMORY_CONTROL_COLLECTION)
        .document(MCP_APP_KEY_MEMORY_GRANTS_DOC_ID)
    )
    snapshot = grant_ref.get(**mcp_auth_rpc_options())
    raw = snapshot.to_dict() if getattr(snapshot, "exists", False) else {}
    grant: object = raw
    for field in ("grants", "mcp", "apps", app_id, "keys", key_id):
        grant = grant.get(field, {}) if isinstance(grant, dict) else {}
    if not expected_scopes and not grant:
        return False
    scopes = grant.get("scopes") if isinstance(grant, dict) else None
    is_current = (
        isinstance(grant, dict)
        and grant.get("enabled") is True
        and grant.get("default_read") is expected_default_read
        and grant.get("archive_read") is False
        and grant.get("write") is expected_write
        and isinstance(scopes, list)
        and all(isinstance(scope, str) for scope in scopes)
        and set(scopes) == set(expected_scopes)
    )
    if is_current:
        return False
    _seed_mcp_memory_grant(
        user_id,
        key_id,
        app_id,
        firestore_client=firestore_client,
        batch=batch,
        scopes=expected_scopes,
    )
    return True


def _delete_mcp_memory_grant(
    user_id: str,
    key_id: str,
    app_id: str = MCP_DEFAULT_APP_ID,
    firestore_client: Any = None,
) -> None:
    firestore_client = firestore_client or _db()
    grant_ref = (
        firestore_client.collection("users")
        .document(user_id)
        .collection(MCP_MEMORY_CONTROL_COLLECTION)
        .document(MCP_APP_KEY_MEMORY_GRANTS_DOC_ID)
    )
    # Keep local import so test suites that stub google.cloud.firestore_v1 don't break on import.
    from google.cloud.firestore_v1.field_path import FieldPath

    # Escape hyphenated segments like default app_id ("mcp-api") and UUID key_ids.
    field_path = FieldPath("grants", "mcp", "apps", app_id, "keys", key_id).to_api_repr()
    try:
        grant_ref.update(
            {
                field_path: firestore.DELETE_FIELD,
                "updated_at": datetime.now(timezone.utc),
            }
        )
    except NotFound:
        return
    except Exception as e:
        logger.warning("Failed to delete MCP memory grant for uid=%s key_id=%s: %s", user_id, key_id, e)


def _valid_cached_auth_context(cached_data: Dict[str, Any]) -> bool:
    scopes = normalize_mcp_scopes(cached_data.get("scopes"), explicit_scopes=True)
    return (
        cached_data.get("auth_context_version") == MCP_API_KEY_AUTH_CONTEXT_VERSION
        and api_key_auth_user_id(cached_data) is not None
        and isinstance(cached_data.get("key_id"), str)
        and bool(cached_data["key_id"])
        and isinstance(cached_data.get("app_id"), str)
        and valid_api_key_app_id(cached_data["app_id"]) == cached_data["app_id"]
        and bool(scopes)
        and not api_key_scopes_need_repair(
            cached_data.get("scopes"),
            scopes,
            allowed_scopes=MCP_SUPPORTED_SCOPES,
            missing_is_valid=False,
        )
    )


def create_mcp_key(
    user_id: str,
    name: str,
    scopes: Optional[list[str]] = None,
    app_id: Optional[str] = MCP_DEFAULT_APP_ID,
    unclaimed_ttl_seconds: Optional[int] = None,
) -> Tuple[str, McpApiKey]:
    """
    Creates a new MCP API key for a user.
    Returns the raw key and the key's metadata.
    """
    if contains_raw_api_key(name):
        raise ApiKeyValidationError("API key name must not contain a raw API key")
    if app_id is None:
        resolved_app_id = MCP_DEFAULT_APP_ID
    else:
        resolved_app_id = valid_api_key_app_id(app_id)
        if resolved_app_id is None:
            raise ApiKeyValidationError("Invalid MCP API key app_id")
    explicit_scopes = scopes is not None
    if explicit_scopes and not validate_mcp_scopes(scopes):
        raise ApiKeyValidationError("Invalid MCP API key scopes")
    if unclaimed_ttl_seconds is not None and (
        isinstance(unclaimed_ttl_seconds, bool)
        or not isinstance(cast(object, unclaimed_ttl_seconds), int)
        or unclaimed_ttl_seconds < MCP_UNCLAIMED_TTL_MIN_SECONDS
        or unclaimed_ttl_seconds > MCP_UNCLAIMED_TTL_MAX_SECONDS
    ):
        raise ApiKeyValidationError(
            f"unclaimed_ttl_seconds must be between {MCP_UNCLAIMED_TTL_MIN_SECONDS} and {MCP_UNCLAIMED_TTL_MAX_SECONDS}"
        )
    raw_key, hashed_key, key_prefix = generate_api_key()
    key_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    resolved_scopes = normalize_mcp_scopes(scopes, explicit_scopes=explicit_scopes)
    firestore_client = _db()

    api_key_doc: Dict[str, Any] = {
        "id": key_id,
        "user_id": user_id,
        "name": name,
        "hashed_key": hashed_key,
        "key_prefix": key_prefix,
        "created_at": now,
        "last_used_at": None,
        "app_id": resolved_app_id,
        "scopes": resolved_scopes,
    }
    if explicit_scopes:
        api_key_doc[MCP_EXPLICIT_SCOPES_FIELD] = True
    if unclaimed_ttl_seconds is not None:
        api_key_doc[MCP_UNCLAIMED_EXPIRES_AT_FIELD] = now + timedelta(seconds=unclaimed_ttl_seconds)
    firestore_client.collection("mcp_api_keys").document(key_id).set(api_key_doc)
    _seed_mcp_memory_grant(
        user_id,
        key_id,
        resolved_app_id,
        firestore_client=firestore_client,
        scopes=resolved_scopes,
    )

    api_key_data = McpApiKey(
        id=key_id,
        name=name,
        key_prefix=key_prefix,
        created_at=now,
        last_used_at=None,
        app_id=resolved_app_id,
        scopes=resolved_scopes,
    )
    return raw_key, api_key_data


def get_mcp_keys_for_user_with_repair_info(
    user_id: str,
    *,
    include_expired_unclaimed: bool = True,
    expired_key_ids: Optional[list[str]] = None,
) -> tuple[list[McpApiKey], frozenset[ApiKeyMetadataRepair]]:
    """
    Retrieves all MCP API keys and bounded metadata-repair reasons for a user.

    When ``include_expired_unclaimed`` is False, keys whose unclaimed TTL has
    elapsed are omitted from the result and their document IDs are appended to
    ``expired_key_ids`` when provided so the caller can sweep them asynchronously.
    """
    keys_ref = _db().collection("mcp_api_keys").where("user_id", "==", user_id)
    docs = keys_ref.stream()
    keys: list[McpApiKey] = []
    repairs: set[ApiKeyMetadataRepair] = set()
    now = datetime.now(timezone.utc)
    for doc in docs:
        raw: object = doc.to_dict()
        data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        if not include_expired_unclaimed and _is_expired_unclaimed_key(data, now=now):
            if expired_key_ids is not None and isinstance(doc.id, str) and doc.id:
                expired_key_ids.append(doc.id)
            continue
        projection = project_api_key_metadata(
            document_id=doc.id,
            raw=data,
            snapshot_create_time=getattr(doc, "create_time", None),
            key_kind="mcp",
        )
        projected = projection.metadata
        repairs.update(projection.repairs)
        projected["app_id"] = normalize_api_key_app_id(data.get("app_id"), default=MCP_DEFAULT_APP_ID)
        if data.get("app_id") != projected["app_id"]:
            repairs.add(ApiKeyMetadataRepair.APP_ID)
        projected["scopes"] = effective_mcp_key_scopes(data)
        if api_key_scopes_need_repair(
            data.get("scopes"),
            normalize_mcp_scopes(data.get("scopes"), explicit_scopes=_has_explicit_mcp_scopes(data)),
            allowed_scopes=MCP_SUPPORTED_SCOPES,
            missing_is_valid=False,
        ):
            repairs.add(ApiKeyMetadataRepair.SCOPES)
        projected["voice_inbox"] = voice_inbox_summary(data)
        keys.append(McpApiKey.model_validate(projected))
    keys.sort(key=lambda key: key.id)
    keys.sort(key=lambda key: key.created_at, reverse=True)
    return keys, frozenset(repairs)


def get_mcp_keys_for_user(user_id: str) -> list[McpApiKey]:
    """Retrieves all MCP API keys for a user."""
    keys, _repairs = get_mcp_keys_for_user_with_repair_info(user_id)
    return keys


def delete_mcp_key(user_id: str, key_id: str, *, require_unclaimed_expired: bool = False) -> bool:
    """
    Deletes an MCP API key. Returns True when a matching key was deleted.

    When ``require_unclaimed_expired`` is True, aborts without deleting if the
    authoritative key document was claimed meanwhile or is not expired.
    """
    firestore_client = _db()
    key_ref = firestore_client.collection("mcp_api_keys").document(key_id)
    key_doc = key_ref.get()
    if key_doc.exists:
        raw: object = key_doc.to_dict()
        key_data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        if key_data.get("user_id") == user_id:
            if require_unclaimed_expired and not _is_expired_unclaimed_key(key_data):
                return False
            hashed_key = key_data.get("hashed_key")
            if not is_valid_api_key_hash(hashed_key):
                raise ApiKeyRevocationUnavailableError("MCP API key credential metadata is invalid")
            try:
                cache_deleted = redis_db.delete_cached_mcp_api_key_strict(hashed_key)
            except Exception as exc:
                raise ApiKeyRevocationUnavailableError("MCP API key cache invalidation failed") from exc
            if cache_deleted is not True:
                raise ApiKeyRevocationUnavailableError("MCP API key cache invalidation was not confirmed")
            # Delete the key first: an auth batch requires this document to
            # exist, so grant repair cannot commit after this deletion.
            key_ref.delete()
            _delete_mcp_memory_grant(
                user_id,
                key_id,
                normalize_api_key_app_id(key_data.get("app_id"), default=MCP_DEFAULT_APP_ID),
                firestore_client=firestore_client,
            )
            return True
    return False


def cleanup_expired_unclaimed_mcp_keys(user_id: str, key_ids: Sequence[str]) -> list[str]:
    """Best-effort deletion of expired unclaimed MCP keys.

    Re-checks expiry on each doc and skips any key still referenced by
    ``lead_agent_key_id`` (or when Lead Agent state cannot be read).
    """
    unique_ids = [key_id for key_id in dict.fromkeys(key_ids) if key_id]
    if not unique_ids:
        return []
    try:
        lead_id = lead_agent_db.stored_lead_agent_id(user_id)
    except Exception as exc:  # noqa: BLE001 - never delete a potential Lead Agent key when unreadable
        logger.warning(
            "expired unclaimed mcp key cleanup skipped: lead agent unreadable uid=%s error=%s",
            user_id,
            type(exc).__name__,
        )
        return []
    deleted: list[str] = []
    for key_id in unique_ids:
        if key_id == lead_id:
            continue
        try:
            if delete_mcp_key(user_id, key_id, require_unclaimed_expired=True):
                deleted.append(key_id)
        except Exception as exc:  # noqa: BLE001 - background cleanup is best-effort
            logger.warning(
                "expired unclaimed mcp key cleanup failed uid=%s key_id=%s error=%s",
                user_id,
                key_id,
                type(exc).__name__,
            )
    return deleted


def retire_superseded_app_keys(user_id: str, active_key_id: str) -> list[str]:
    """Retire older ``<Agent> (Omi app)`` keys once a newer key for the same agent has been used.

    Mirrors ``supersededAgentKeys`` in the mobile app so rotation takes effect even if
    the user closes Omi before the agent connects. If a superseded key still holds the
    Lead Agent pointer, migrate the pointer (and recent pending prompts) to the newest
    used key first; skip deleting that key if migration fails.
    """
    expired_ids: list[str] = []
    keys, _repairs = get_mcp_keys_for_user_with_repair_info(
        user_id,
        include_expired_unclaimed=False,
        expired_key_ids=expired_ids,
    )
    active_key = next((key for key in keys if key.id == active_key_id), None)
    superseded: list[McpApiKey] = []
    newest_used: Optional[McpApiKey] = None
    if active_key is not None and agent_for_key_name(active_key.name) != "manual_key":
        same_agent = [key for key in keys if is_same_app_agent(key.name, active_key.name)]
        used = [key for key in same_agent if key.last_used_at is not None]
        if used:
            newest_used = max(used, key=lambda key: (key.created_at, key.id))
            superseded = [
                key for key in same_agent if key.id != newest_used.id and key.created_at < newest_used.created_at
            ]

    if superseded and newest_used is not None:
        superseded_ids = {key.id for key in superseded}
        try:
            lead_id = lead_agent_db.stored_lead_agent_id(user_id)
        except Exception as exc:  # noqa: BLE001 - never revoke when Lead Agent state is unknown
            logger.warning(
                "superseded app key retirement skipped: lead agent unreadable uid=%s error=%s",
                user_id,
                type(exc).__name__,
            )
            superseded = []
            lead_id = None
        if lead_id is not None and lead_id in superseded_ids:
            if key_supports_voice_inbox(newest_used.name):
                try:
                    moved = lead_agent_db.rotate_lead_agent_key(user_id, lead_id, newest_used.id)
                except Exception as exc:  # noqa: BLE001 - keep old Lead Agent key until moved
                    logger.warning(
                        "superseded app key lead migration failed uid=%s old=%s new=%s error=%s",
                        user_id,
                        lead_id,
                        newest_used.id,
                        type(exc).__name__,
                    )
                    superseded = [key for key in superseded if key.id != lead_id]
                else:
                    if moved:
                        try:
                            import utils.voice_inbox as voice_inbox_utils

                            voice_inbox_utils.move_pending_prompts_sync(user_id, lead_id, newest_used.id)
                        except Exception as exc:  # noqa: BLE001 - prompt handoff is best-effort
                            logger.warning(
                                "superseded app key pending prompt handoff failed uid=%s error=%s",
                                user_id,
                                type(exc).__name__,
                            )
                    else:
                        # Pointer moved elsewhere or newest_used was deleted by a newer task:
                        # keep old_lead_id if the pointer still references it.
                        try:
                            current_lead_id = lead_agent_db.stored_lead_agent_id(user_id)
                        except Exception:  # noqa: BLE001 - fail safe on unreadable pointer
                            current_lead_id = lead_id
                        if current_lead_id == lead_id:
                            superseded = [key for key in superseded if key.id != lead_id]
            else:
                superseded = [key for key in superseded if key.id != lead_id]

    deleted: list[str] = []
    for key in superseded:
        try:
            if delete_mcp_key(user_id, key.id):
                deleted.append(key.id)
        except Exception as exc:  # noqa: BLE001 - best-effort retirement; client load() retries
            logger.warning(
                "superseded app key retirement failed uid=%s key_id=%s error=%s",
                user_id,
                key.id,
                type(exc).__name__,
            )
    if expired_ids:
        deleted.extend(cleanup_expired_unclaimed_mcp_keys(user_id, [k for k in expired_ids if k not in deleted]))
    return deleted


def get_user_id_by_api_key(api_key: str) -> Optional[str]:
    """
    Verifies an API key and returns the associated user ID.
    Uses a cache to avoid frequent database lookups.
    Also updates the last_used_at timestamp on cache miss.
    """
    auth_context = get_user_and_scopes_by_api_key(api_key)
    return auth_context.get("user_id") if auth_context else None


def get_api_key_auth_result(api_key: str) -> ApiKeyAuthLookupResult:
    """
    Verifies an MCP API key and returns uid plus server-owned app/key/scopes.

    MCP keys receive the compatible default agent scopes; risky capabilities
    such as People cleanup remain explicit opt-ins. Older key documents may be
    missing the app identity, scopes, and memory grant state introduced by the
    app/key grant layer; repair them lazily on successful authentication so
    existing agents keep working without regenerating keys.
    """
    if not _MCP_API_KEY_PATTERN.fullmatch(api_key or ""):
        return ApiKeyAuthLookupResult(context=None)
    secret_part = api_key.replace("omi_mcp_", "", 1)
    hashed_key = hash_api_key(secret_part)
    return _get_api_key_auth_result(hashed_key)


def _get_api_key_auth_result(hashed_key: str, *, cache_available: bool = True) -> ApiKeyAuthLookupResult:
    """Use Firestore only after an unreadable marker; never reuse a prior read.

    The deny side of the revocation fence runs at every checkpoint — entry,
    after the cache read, after the Firestore read, and after the atomic
    repair batch commits — even on paths where a malformed cache payload
    already disabled the positive cache, so a concurrent revoke cannot slip
    through a cache-error path. An unreadable marker (None) reloads the
    lookup once without the positive cache; on that reloaded pass the marker
    read is not retried, and the authoritative Firestore record decides.
    """
    repairs: set[ApiKeyAuthRepair] = set()
    revoked = api_key_cache.is_revoked("mcp", hashed_key)
    if revoked is True:
        return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))
    if cache_available:
        if revoked is None:
            return _get_api_key_auth_result(hashed_key, cache_available=False)
        cache_available = revoked is False
    if not cache_available:
        repairs.add(ApiKeyAuthRepair.CACHE_READ)

    cache_read = redis_db.read_cached_mcp_api_key_auth_context(hashed_key) if cache_available else None
    if cache_read is not None and cache_read.mode == ApiKeyCacheReadMode.ERROR:
        # A malformed payload only disables the positive cache for this
        # authentication; the deny-side fence checks below still run.
        cache_available = False
        repairs.add(ApiKeyAuthRepair.CACHE_READ)
    cached_data = cache_read.data if cache_read is not None and cache_read.mode == ApiKeyCacheReadMode.HIT else None
    if cached_data and _valid_cached_auth_context(cached_data):
        revoked = api_key_cache.is_revoked("mcp", hashed_key)
        if revoked is True:
            return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))
        if revoked is False:
            return ApiKeyAuthLookupResult(
                context={
                    "user_id": cached_data["user_id"],
                    "scopes": normalize_mcp_scopes(cached_data.get("scopes"), explicit_scopes=True),
                    "key_id": cached_data["key_id"],
                    "app_id": cached_data["app_id"],
                    # Telemetry only; entries cached before the label existed read "unknown".
                    "agent": bounded_agent(cached_data.get("agent")),
                }
            )
        cache_available = False
        repairs.add(ApiKeyAuthRepair.CACHE_READ)

    firestore_client = mcp_auth_client(data_plane=False) or _db()
    keys_ref = firestore_client.collection("mcp_api_keys").where("hashed_key", "==", hashed_key).limit(1)
    # Bounded deadline: this lookup gates the request and runs on a shared thread
    # pool, so a Firestore outage must not park a worker for the client's default
    # 300-second retry deadline (rationale in database/mcp_auth_read.py).
    docs = list(mcp_auth_stream(keys_ref))

    if not docs:
        return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))

    # Deny-side fence runs unconditionally — including after a cache-read
    # ERROR — because the fallback below trusts this authoritative record.
    revoked = api_key_cache.is_revoked("mcp", hashed_key)
    if revoked is True:
        return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))
    if revoked is None and cache_available:
        return _get_api_key_auth_result(hashed_key, cache_available=False)
    key_doc = docs[0]
    raw: object = key_doc.to_dict()
    key_data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
    user_id = api_key_auth_user_id(key_data)
    key_id = key_doc.id if isinstance(key_doc.id, str) and key_doc.id else None
    if user_id is None or key_id is None:
        return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))
    now = datetime.now(timezone.utc)
    if _is_expired_unclaimed_key(key_data, now=now):
        from utils.mcp_key_telemetry import schedule_expired_mcp_key_cleanup

        schedule_expired_mcp_key_cleanup(user_id, [key_id])
        return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))
    if key_data.get("id") != key_id:
        repairs.add(ApiKeyAuthRepair.DOCUMENT_ID)
    # Missing app identity predates the app/key grant contract and is repairable.
    # A present malformed identity is ambiguous credential state and must fail auth.
    if "app_id" not in key_data:
        app_id = MCP_DEFAULT_APP_ID
        repairs.add(ApiKeyAuthRepair.APP_ID)
    else:
        app_id = valid_api_key_app_id(key_data.get("app_id"))
        if app_id is None:
            return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))
    explicit_scopes = _has_explicit_mcp_scopes(key_data)
    # Keep the original preset in storage so rollback restores its exact grants.
    scopes = normalize_mcp_scopes(key_data.get("scopes"), explicit_scopes=explicit_scopes)
    effective_scopes = effective_mcp_key_scopes(key_data)
    if api_key_scopes_need_repair(
        key_data.get("scopes"),
        scopes,
        allowed_scopes=MCP_SUPPORTED_SCOPES,
        missing_is_valid=False,
    ):
        repairs.add(ApiKeyAuthRepair.SCOPES)

    # Telemetry & first-use retirement: defer the one-time Redis claim until
    # AFTER the atomic Firestore batch commits and passes the final revocation
    # fence, so a transient commit failure cannot burn the claim and block
    # retry retirement.
    agent = agent_for_key_name(key_data.get("name"))
    was_unclaimed = key_data.get("last_used_at") is None
    key_created_at = key_data.get("created_at")

    key_ref = key_doc.reference
    # Firestore batches are atomic; update requires the key to still exist.
    # If revoke deletes it before commit, the grant SET cannot commit either.
    # If this batch wins, revoke deletes the key before removing that grant.
    batch = firestore_client.batch()
    update_payload: Dict[str, Any] = {
        "id": key_id,
        "last_used_at": now,
        "app_id": app_id,
        "scopes": scopes,
    }
    if MCP_UNCLAIMED_EXPIRES_AT_FIELD in key_data:
        update_payload[MCP_UNCLAIMED_EXPIRES_AT_FIELD] = firestore.DELETE_FIELD
    if frozenset(scopes) == LEGACY_READ_SCOPES:
        # Never repair malformed scopes into the eligible four-scope preset.
        update_payload.pop("scopes")
    if explicit_scopes:
        update_payload[MCP_EXPLICIT_SCOPES_FIELD] = True
    batch.update(key_ref, update_payload)
    if _ensure_mcp_memory_grant(user_id, key_id, app_id, firestore_client, batch, key_scopes=scopes):
        repairs.add(ApiKeyAuthRepair.MEMORY_GRANT)
    try:
        batch.commit(**mcp_auth_rpc_options())
    except NotFound:
        return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))
    if cache_available:
        cache_written = redis_db.cache_mcp_api_key_auth_context(
            hashed_key,
            user_id,
            effective_scopes,
            key_id=key_id,
            app_id=app_id,
            auth_context_version=MCP_API_KEY_AUTH_CONTEXT_VERSION,
            agent=agent,
        )
        if cache_written is not True:
            repairs.add(ApiKeyAuthRepair.CACHE_WRITE)

    # Final deny-side fence after the atomic repair batch commits: a revoke
    # that landed while this authentication was in flight still denies.
    revoked = api_key_cache.is_revoked("mcp", hashed_key)
    if revoked is True:
        return ApiKeyAuthLookupResult(context=None, repairs=frozenset(repairs))
    if revoked is None and cache_available:
        return _get_api_key_auth_result(hashed_key, cache_available=False)
    first_use = was_unclaimed and bool(key_id) and redis_db.claim_mcp_key_first_use(key_id)
    return ApiKeyAuthLookupResult(
        context={
            "user_id": user_id,
            "scopes": effective_scopes,
            "key_id": key_id,
            "app_id": app_id,
            "agent": agent,
            "first_use": first_use,
            "key_created_at": key_created_at if isinstance(key_created_at, datetime) else None,
        },
        repairs=frozenset(repairs),
    )


def get_user_and_scopes_by_api_key(api_key: str) -> Optional[Dict[str, Any]]:
    return get_api_key_auth_result(api_key).context
