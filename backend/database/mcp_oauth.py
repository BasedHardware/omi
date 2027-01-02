import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, TypedDict, cast
import re
import ipaddress
from urllib.parse import unquote, urlsplit

import grpc
from google.cloud import firestore
from google.api_core import exceptions as google_api_exceptions
from google.api_core.exceptions import Aborted, DeadlineExceeded, InvalidArgument, ServiceUnavailable

from config.mcp_agents import MUSE_CLIENT_ID, MUSE_REDIRECT_URIS
from config.mcp_scopes import CONNECTOR_ACCESS_REGISTRY
from config.mcp_client_ids import is_url_form_client_id
from config.mcp_resource_urls import canonical_mcp_resource_url, legacy_mcp_resource_url, mcp_resource_urls_match
import database.mcp_cache_integrity as mcp_cache_integrity
import database.mcp_client_metadata as mcp_client_metadata
import database.mcp_token_cache as mcp_token_cache
from database._client import data_plane_db as db
from database._client import is_expired_transaction_error
from database.mcp_auth_read import mcp_auth_client, mcp_auth_read, mcp_auth_rpc_options, mcp_auth_transaction
from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
from database.memory_app_key_grants import (
    APP_KEY_MEMORY_GRANT_DOC_ID,
    APP_KEY_MEMORY_GRANTS_COLLECTION,
    MCP_CONSUMER,
    build_app_key_scope_grant_contract_state,
)
from utils.mcp_scopes import MCP_SUPPORTED_SCOPES

PRODUCTION_MCP_RESOURCE_URL = "https://api.omi.me/v1/mcp"
# Omi Beta intentionally serves MCP data from dev while retaining the production
# OAuth authority and its production Firestore grants.
BETA_MCP_RESOURCE_URL = "https://api.omiapi.com/v1/mcp"
# Deployed environments may still pass a ``/sse``-suffixed resource URL; the
# module always exposes the canonical form so metadata and validation stay
# consistent regardless of config age.
MCP_RESOURCE_URL = canonical_mcp_resource_url(os.getenv("MCP_RESOURCE_URL", PRODUCTION_MCP_RESOURCE_URL))
MCP_LEGACY_RESOURCE_URL = legacy_mcp_resource_url(MCP_RESOURCE_URL)

DEFAULT_CLIENT_ID = os.getenv("MCP_OAUTH_CHATGPT_CLIENT_ID", "omi-chatgpt-prod")
DEFAULT_CLIENT_NAME = os.getenv("MCP_OAUTH_CHATGPT_CLIENT_NAME", "ChatGPT")
DEFAULT_CLAUDE_CLIENT_ID = os.getenv("MCP_OAUTH_CLAUDE_CLIENT_ID", "omi-claude-prod")
DEFAULT_CLAUDE_CLIENT_NAME = os.getenv("MCP_OAUTH_CLAUDE_CLIENT_NAME", "Claude")
DEFAULT_PUBLIC_CLIENT_ID = os.getenv("MCP_OAUTH_PUBLIC_CLIENT_ID", "omi-mcp-public")
DEFAULT_PUBLIC_CLIENT_NAME = os.getenv("MCP_OAUTH_PUBLIC_CLIENT_NAME", "Omi MCP Public")
SUPPORTED_SCOPES = MCP_SUPPORTED_SCOPES
ACCESS_TOKEN_TTL_SECONDS = int(os.getenv("MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS", "3600"))
AUTH_CODE_TTL_SECONDS = int(os.getenv("MCP_OAUTH_AUTH_CODE_TTL_SECONDS", "600"))
REFRESH_TOKEN_TTL_DAYS = int(os.getenv("MCP_OAUTH_REFRESH_TOKEN_TTL_DAYS", "365"))
MCP_OAUTH_REPLAY_GRACE_SECONDS = int(os.getenv("MCP_OAUTH_REPLAY_GRACE_SECONDS", "120"))
# Grace bounds the WINDOW of benign concurrent replays; this bounds the COUNT.
# A replayed refresh token may mint at most this many replacement pairs before
# the grant is treated as hostile and revoked (replay replay-detection).
MCP_OAUTH_REPLAY_REISSUE_LIMIT = int(os.getenv("MCP_OAUTH_REPLAY_REISSUE_LIMIT", "2"))
PKCE_ALLOWED_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
SUPPORTED_TOKEN_AUTH_METHODS = ["client_secret_post", "none"]
DYNAMIC_CLIENT_REDIRECT_URI_LIMIT = 10
DYNAMIC_CLIENT_REDIRECT_URI_MAX_LENGTH = 2048
DYNAMIC_CLIENT_REGISTRATION_MODE = "dynamic_public_pkce"
DYNAMIC_CLIENT_REGISTRATIONS_COLLECTION = "mcp_oauth_dynamic_client_registrations"
DYNAMIC_CLIENT_GRANT_TYPES = ("authorization_code", "refresh_token")
# A dynamically registered client that never completes a token exchange expires
# after the unused TTL; once it has been used, each successful token response
# slides its expiry forward by the idle TTL. ``expires_at`` is also the Firestore
# TTL field declared in deploy/mcp-oauth-dynamic-client-retention.json, but reads
# enforce it directly because TTL deletion can lag by a day or more.
DYNAMIC_CLIENT_UNUSED_TTL_HOURS = max(1, int(os.getenv("MCP_OAUTH_DYNAMIC_CLIENT_UNUSED_TTL_HOURS", "168")))
DYNAMIC_CLIENT_IDLE_TTL_DAYS = max(1, int(os.getenv("MCP_OAUTH_DYNAMIC_CLIENT_IDLE_TTL_DAYS", "90")))
# Sliding the expiry costs two writes, so a client is touched at most once per
# interval no matter how often it refreshes tokens.
DYNAMIC_CLIENT_TOUCH_INTERVAL_SECONDS = 24 * 60 * 60
PUBLIC_CHATGPT_CLIENT_IDS = set(CONNECTOR_ACCESS_REGISTRY["chatgpt"]["client_ids"])
# Read scopes the first-party ChatGPT directory experience assumes a ChatGPT
# grant carries (served to clients by the connector-access contract). ChatGPT's
# directory authorization flow requests only ``memories.read``, which would
# leave every grant below this floor and the app's screens permanently showing
# "Needs more access", so narrow explicit requests from these clients are
# widened to the floor at scope-normalization time.
CHATGPT_READ_SCOPE_FLOOR = frozenset(CONNECTOR_ACCESS_REGISTRY["chatgpt"]["required_scopes"])
PRODUCTION_CROSS_PLANE_CLIENT_IDS = {"omi-chatgpt-prod", "omi-claude-prod"}
CHATGPT_CONNECTOR_REDIRECT_URI_PREFIX = "https://chatgpt.com/connector/oauth/"
CLAUDE_CONNECTOR_REDIRECT_URI = "https://claude.ai/api/mcp/auth_callback"
MUSE_CLIENT_NAME = "Muse (Meta)"


class AccountDeletionAccessBlocked(RuntimeError):
    """Raised when an OAuth write loses the deletion-admission race."""


class RefreshRotationUnavailable(RuntimeError):
    """Refresh rotation exhausted its transient Firestore retry budget."""


logger = logging.getLogger(__name__)


# --- OAuth token document contracts (Firestore write-path shapes) ------------


class OAuthAccessTokenDict(TypedDict):
    """MCP OAuth access-token document (mcp_oauth_access_tokens).

    Every field is populated when the document is written, so all keys are
    treated as required by the write-path contract.
    """

    id: str
    grant_id: str
    uid: str
    client_id: str
    resource: str
    scopes: List[str]
    created_at: datetime
    expires_at: datetime
    revoked_at: Optional[datetime]


class OAuthRefreshTokenDict(TypedDict):
    """MCP OAuth refresh-token document (mcp_oauth_refresh_tokens).

    Every field is populated when the document is written, so all keys are
    treated as required by the write-path contract.
    """

    id: str
    grant_id: str
    token_family_id: str
    uid: str
    client_id: str
    resource: str
    scopes: List[str]
    created_at: datetime
    expires_at: datetime
    used_at: Optional[datetime]
    replaced_by: Optional[str]
    revoked_at: Optional[datetime]
    replay_detected_at: Optional[datetime]


def _typed_transactional(func: Callable[..., Any]) -> Callable[..., Any]:
    """Typed shim around firestore.transactional (SDK stub gap)."""
    return firestore.transactional(func)  # type: ignore[reportUnknownMemberType]  # firestore transactional decorator is untyped


def _typed_doc(doc: Any) -> Dict[str, Any]:
    """Typed adapter for Firestore DocumentSnapshot.to_dict()."""
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _csv_env(name: str) -> List[str]:
    return [value.strip() for value in os.getenv(name, "").split(",") if value.strip()]


def _csv_values(value: object) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in cast(List[Any], value) if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def _secret_hash_from_config(config: Dict[str, Any]) -> str:
    secret_hash: Any = config.get("client_secret_hash") or config.get("secret_hash") or ""
    secret_hash_env = config.get("client_secret_hash_env") or config.get("secret_hash_env")
    if secret_hash_env:
        secret_hash = os.getenv(str(secret_hash_env), secret_hash)
    secret_env = config.get("client_secret_env") or config.get("secret_env")
    secret = os.getenv(str(secret_env), "") if secret_env else config.get("client_secret") or config.get("secret") or ""
    return str(secret_hash or (hash_secret(str(secret)) if secret else ""))


def _client_from_config(config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    client_id = str(config.get("client_id") or config.get("id") or "").strip()
    if not client_id:
        return None
    auth_method: Any = config.get("token_endpoint_auth_method")
    if auth_method is None:
        public_value: Any = config.get("public")
        if public_value is not None and not isinstance(public_value, bool):
            return None
        client_type = str(config.get("client_type") or "").lower()
        if client_type and client_type not in ("public", "confidential"):
            return None
        auth_method = "none" if public_value is True or client_type == "public" else "client_secret_post"
    auth_method = str(auth_method)
    if auth_method not in SUPPORTED_TOKEN_AUTH_METHODS:
        return None
    client: Dict[str, Any] = {
        "id": client_id,
        "name": config.get("name") or client_id,
        "registration_mode": config.get("registration_mode") or "env",
        "allowed_redirect_uris": _csv_values(config.get("allowed_redirect_uris") or config.get("redirect_uris")),
        "allowed_redirect_uri_prefixes": _csv_values(
            config.get("allowed_redirect_uri_prefixes") or config.get("redirect_uri_prefixes")
        ),
        "allowed_resources": _csv_values(config.get("allowed_resources") or config.get("resources"))
        or [MCP_RESOURCE_URL],
        "allowed_scopes": _csv_values(config.get("allowed_scopes") or config.get("scopes")) or SUPPORTED_SCOPES,
        "token_endpoint_auth_method": auth_method,
        "client_secret_hash": _secret_hash_from_config(config) if auth_method == "client_secret_post" else "",
        "disabled_at": config.get("disabled_at"),
    }
    return client


def _env_clients() -> Dict[str, Dict[str, Any]]:
    raw_clients = os.getenv("MCP_OAUTH_CLIENTS_JSON", "")
    if not raw_clients:
        return {}
    try:
        parsed = json.loads(raw_clients)
    except json.JSONDecodeError:
        return {}
    entries: List[Dict[str, Any]] = []
    if isinstance(parsed, dict):
        for client_id, config in cast(Dict[Any, Any], parsed).items():
            if isinstance(config, dict):
                entries.append({"client_id": client_id, **cast(Dict[str, Any], config)})
    elif isinstance(parsed, list):
        for config in cast(List[Any], parsed):
            if isinstance(config, dict):
                entries.append(cast(Dict[str, Any], config))
    clients: Dict[str, Dict[str, Any]] = {}
    for entry in entries:
        client = _client_from_config(entry)
        if client:
            clients[client["id"]] = client
    return clients


def _legacy_chatgpt_client(client_id: Optional[str] = None) -> Dict[str, Any]:
    resolved_client_id = client_id or DEFAULT_CLIENT_ID
    secret = os.getenv("MCP_OAUTH_CHATGPT_CLIENT_SECRET", "")
    secret_hash = os.getenv("MCP_OAUTH_CHATGPT_CLIENT_SECRET_SHA256", "")
    auth_method = os.getenv("MCP_OAUTH_CHATGPT_TOKEN_AUTH_METHOD", "").strip()
    if not auth_method and resolved_client_id in PUBLIC_CHATGPT_CLIENT_IDS:
        auth_method = "none"
    auth_method = auth_method or "client_secret_post"
    if auth_method not in SUPPORTED_TOKEN_AUTH_METHODS:
        auth_method = "client_secret_post"
    return {
        "id": resolved_client_id,
        "name": DEFAULT_CLIENT_NAME,
        "registration_mode": "legacy_env",
        "allowed_redirect_uris": _csv_env("MCP_OAUTH_CHATGPT_REDIRECT_URIS"),
        "allowed_redirect_uri_prefixes": (
            [CHATGPT_CONNECTOR_REDIRECT_URI_PREFIX] if resolved_client_id in PUBLIC_CHATGPT_CLIENT_IDS else []
        ),
        "allowed_resources": [MCP_RESOURCE_URL],
        "allowed_scopes": SUPPORTED_SCOPES,
        "token_endpoint_auth_method": auth_method,
        "client_secret_hash": secret_hash
        or (hash_secret(secret) if secret and auth_method == "client_secret_post" else ""),
        "disabled_at": None,
    }


def _default_claude_client() -> Dict[str, Any]:
    return {
        "id": DEFAULT_CLAUDE_CLIENT_ID,
        "name": DEFAULT_CLAUDE_CLIENT_NAME,
        "registration_mode": "claude_env",
        "allowed_redirect_uris": _csv_env("MCP_OAUTH_CLAUDE_REDIRECT_URIS") or [CLAUDE_CONNECTOR_REDIRECT_URI],
        "allowed_redirect_uri_prefixes": [],
        "allowed_resources": [MCP_RESOURCE_URL],
        "allowed_scopes": SUPPORTED_SCOPES,
        "token_endpoint_auth_method": "none",
        "client_secret_hash": "",
        "disabled_at": None,
    }


def _muse_client() -> Dict[str, Any]:
    """Muse asks the person for a client ID and has no metadata document, so
    Omi pre-registers it: public PKCE, Meta's callback only, read scopes only."""
    return {
        "id": MUSE_CLIENT_ID,
        "name": MUSE_CLIENT_NAME,
        "registration_mode": "builtin_agent",
        "allowed_redirect_uris": list(MUSE_REDIRECT_URIS),
        "allowed_redirect_uri_prefixes": [],
        "allowed_resources": [MCP_RESOURCE_URL],
        "allowed_scopes": list(CONNECTOR_ACCESS_REGISTRY["muse"]["default_scopes"]),
        "token_endpoint_auth_method": "none",
        "client_secret_hash": "",
        "disabled_at": None,
    }


def _public_redirect_uris() -> List[str]:
    return _csv_env("MCP_OAUTH_PUBLIC_REDIRECT_URIS") or _csv_env("MCP_OAUTH_CHATGPT_REDIRECT_URIS")


def _builtin_public_chatgpt_client(client_id: str) -> Optional[Dict[str, Any]]:
    """Built-in public PKCE clients the desktop references by stable id."""
    if client_id not in PUBLIC_CHATGPT_CLIENT_IDS:
        return None
    redirect_uris = _public_redirect_uris()
    if not redirect_uris:
        return None
    return {
        "id": client_id,
        "name": DEFAULT_CLIENT_NAME,
        "registration_mode": "builtin_public_chatgpt",
        "allowed_redirect_uris": redirect_uris,
        "allowed_resources": [MCP_RESOURCE_URL],
        "allowed_scopes": SUPPORTED_SCOPES,
        "token_endpoint_auth_method": "none",
        "client_secret_hash": "",
        "disabled_at": None,
    }


def _finalize_client(client: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Apply built-in provider defaults to configured and generated clients."""
    if not client:
        return None
    finalized = dict(client)
    client_id = finalized.get("id")
    if client_id in PUBLIC_CHATGPT_CLIENT_IDS:
        prefixes: List[str] = list(finalized.get("allowed_redirect_uri_prefixes") or [])
        if CHATGPT_CONNECTOR_REDIRECT_URI_PREFIX not in prefixes:
            prefixes.append(CHATGPT_CONNECTOR_REDIRECT_URI_PREFIX)
        finalized["allowed_redirect_uri_prefixes"] = prefixes
    if client_id in PRODUCTION_CROSS_PLANE_CLIENT_IDS and mcp_resource_urls_match(
        MCP_RESOURCE_URL, PRODUCTION_MCP_RESOURCE_URL
    ):
        resources = _csv_values(finalized.get("allowed_resources")) or [MCP_RESOURCE_URL]
        if not any(mcp_resource_urls_match(BETA_MCP_RESOURCE_URL, allowed) for allowed in resources):
            resources.append(BETA_MCP_RESOURCE_URL)
        finalized["allowed_resources"] = resources
    return finalized


def _default_public_client() -> Optional[Dict[str, Any]]:
    redirect_uris = _public_redirect_uris()
    if not redirect_uris:
        return None
    return {
        "id": DEFAULT_PUBLIC_CLIENT_ID,
        "name": DEFAULT_PUBLIC_CLIENT_NAME,
        "registration_mode": "public_env",
        "allowed_redirect_uris": redirect_uris,
        "allowed_resources": [MCP_RESOURCE_URL],
        "allowed_scopes": SUPPORTED_SCOPES,
        "token_endpoint_auth_method": "none",
        "client_secret_hash": "",
        "disabled_at": None,
    }


def get_client(client_id: str) -> Optional[Dict[str, Any]]:
    # URL-form client ids are Client ID Metadata Document URLs (CIMD). They
    # contain '/', so they can never be Firestore document ids — resolve them
    # through the metadata-document path before the registry lookup.
    if is_url_form_client_id(client_id):
        url_client = mcp_client_metadata.get_url_client(client_id)
        if url_client is not None:
            url_client["allowed_resources"] = [MCP_RESOURCE_URL]
        return _finalize_client(url_client)
    client: Optional[Dict[str, Any]] = None
    doc = db.collection("mcp_oauth_clients").document(client_id).get()
    # The Muse document created for its first live test predates the built-in
    # client; once it is disabled, the built-in client takes over instead of
    # leaving Muse without a client.
    if doc.exists and client_id == MUSE_CLIENT_ID and _typed_doc(doc).get("disabled_at"):
        return _finalize_client(_muse_client())
    if doc.exists:
        data: Dict[str, Any] = _typed_doc(doc)
        data.setdefault("id", client_id)
        data.setdefault("allowed_resources", [MCP_RESOURCE_URL])
        data.setdefault("allowed_scopes", SUPPORTED_SCOPES)
        data.setdefault("token_endpoint_auth_method", "client_secret_post")
        data.setdefault("allowed_redirect_uri_prefixes", [])
        if dynamic_client_is_expired(data, _now()):
            return None
        client = data
    else:
        env_client = _env_clients().get(client_id)
        if env_client:
            client = env_client
        elif client_id == DEFAULT_CLIENT_ID:
            client = _legacy_chatgpt_client()
        elif client_id in PUBLIC_CHATGPT_CLIENT_IDS:
            client = _legacy_chatgpt_client(client_id)
        elif client_id == DEFAULT_CLAUDE_CLIENT_ID:
            client = _default_claude_client()
        elif client_id == DEFAULT_PUBLIC_CLIENT_ID:
            client = _default_public_client()
        elif client_id == MUSE_CLIENT_ID:
            client = _muse_client()
        else:
            client = _builtin_public_chatgpt_client(client_id)
    return _finalize_client(client)


def validate_dynamic_redirect_uris(redirect_uris: object) -> List[str]:
    """Validate exact redirect URIs for a dynamically registered public client."""
    if not isinstance(redirect_uris, list) or not redirect_uris:
        raise ValueError("redirect_uris must be a non-empty array")
    if len(redirect_uris) > DYNAMIC_CLIENT_REDIRECT_URI_LIMIT:
        raise ValueError(f"redirect_uris supports at most {DYNAMIC_CLIENT_REDIRECT_URI_LIMIT} entries")

    validated: List[str] = []
    for value in cast(List[Any], redirect_uris):
        if not isinstance(value, str) or not value or value != value.strip():
            raise ValueError("redirect_uris must contain non-empty URI strings")
        if len(value) > DYNAMIC_CLIENT_REDIRECT_URI_MAX_LENGTH:
            raise ValueError("redirect_uri is too long")
        try:
            parts = urlsplit(value)
            _ = parts.port
        except ValueError as exc:
            raise ValueError("redirect_uri is invalid") from exc
        if not parts.hostname or parts.username or parts.password or parts.fragment:
            raise ValueError("redirect_uri must be an absolute URI without credentials or a fragment")
        if parts.scheme == "https":
            pass
        elif parts.scheme == "http":
            is_loopback = parts.hostname == "localhost"
            if not is_loopback:
                try:
                    is_loopback = ipaddress.ip_address(parts.hostname).is_loopback
                except ValueError:
                    is_loopback = False
            if not is_loopback:
                raise ValueError("http redirect_uri must use localhost or a loopback IP address")
        else:
            raise ValueError("redirect_uri must use https or loopback http")
        if value not in validated:
            validated.append(value)
    return validated


class DynamicClientMetadataError(ValueError):
    """Bad non-redirect registration metadata; the message is fixed text, safe to return to the client."""


def _normalize_dynamic_grant_types(grant_types: Optional[List[str]]) -> List[str]:
    requested = set(grant_types or ["authorization_code"])
    if "authorization_code" not in requested or not requested.issubset(DYNAMIC_CLIENT_GRANT_TYPES):
        raise DynamicClientMetadataError("grant_types must include authorization_code and may include refresh_token")
    return [grant for grant in DYNAMIC_CLIENT_GRANT_TYPES if grant in requested]


def dynamic_client_fingerprint(client_name: str, redirect_uris: List[str], grant_types: List[str]) -> str:
    """Stable identity of the registration metadata that decides client behavior.

    Redirect URI order does not change which redirects are allowed, so it does
    not change the fingerprint. Auth method and response types are fixed for
    dynamic clients (public PKCE, ``code``) and are pinned into the digest so a
    future relaxation cannot collide with today's clients.
    """
    canonical = json.dumps(
        {
            "client_name": client_name,
            "redirect_uris": sorted(redirect_uris),
            "grant_types": sorted(grant_types),
            "token_endpoint_auth_method": "none",
            "response_types": ["code"],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _dynamic_client_expiry(client: Dict[str, Any]) -> Optional[datetime]:
    expires_at = client.get("expires_at")
    if isinstance(expires_at, datetime):
        return expires_at
    created_at = client.get("created_at")
    if isinstance(created_at, datetime):
        return created_at + timedelta(hours=DYNAMIC_CLIENT_UNUSED_TTL_HOURS)
    return None


def dynamic_client_is_expired(client: Dict[str, Any], now: datetime) -> bool:
    """True when a dynamically registered client is past its expiry.

    Only dynamic registrations expire; operator-provisioned clients never carry
    this registration mode. A dynamic client with no usable timestamps fails
    closed.
    """
    if client.get("registration_mode") != DYNAMIC_CLIENT_REGISTRATION_MODE:
        return False
    expiry = _dynamic_client_expiry(client)
    return expiry is None or expiry <= now


def _dynamic_redirect_host(uri: str) -> str:
    """ASCII (IDNA) host of a validated redirect URI, for display."""
    hostname = urlsplit(uri).hostname or ""
    try:
        return hostname.encode("idna").decode("ascii")
    except UnicodeError:
        return hostname.encode("ascii", "backslashreplace").decode("ascii")


def register_dynamic_public_client(
    client_name: Optional[str],
    redirect_uris: object,
    grant_types: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Persist an RFC 7591 public PKCE client using exact redirect matching.

    Registration is idempotent: re-registering identical metadata (client name,
    redirect URI set, grant types) while the earlier client is still live
    returns that client and extends its expiry instead of writing a new client
    document. Dynamic clients are public (no secret), so returning an existing
    ``client_id`` discloses nothing a caller could not obtain by registering the
    same metadata, and the exact redirect allowlist still binds every code to
    the registered redirect URIs. Expired or disabled clients are never revived;
    re-registration mints a fresh ``client_id`` so tokens issued to the old one
    stay dead. The returned dict carries ``reused`` to tell the two apart.
    """
    validated_redirect_uris = validate_dynamic_redirect_uris(redirect_uris)
    raw_name = (client_name or "MCP client").strip()
    if not raw_name or len(raw_name) > 100:
        raise DynamicClientMetadataError("client_name must be between 1 and 100 characters")
    # Same treatment as CIMD names: NFKC, no bidi/control characters, and the
    # redirect host (of the sorted-first URI, so order does not change identity) appended so a self-chosen name like "ChatGPT" can never
    # read as a registered connector on the consent screen.
    clean_name = mcp_client_metadata.sanitize_client_name(raw_name)
    if not clean_name:
        raise DynamicClientMetadataError("client_name must contain printable characters")
    resolved_name = f"{clean_name} ({_dynamic_redirect_host(sorted(validated_redirect_uris)[0])})"
    resolved_grant_types = _normalize_dynamic_grant_types(grant_types)
    fingerprint = dynamic_client_fingerprint(resolved_name, validated_redirect_uris, resolved_grant_types)
    registration_ref = db.collection(DYNAMIC_CLIENT_REGISTRATIONS_COLLECTION).document(fingerprint)
    transaction = db.transaction()

    @_typed_transactional
    def _register(transaction: Any) -> Dict[str, Any]:
        now = _now()
        unused_expiry = now + timedelta(hours=DYNAMIC_CLIENT_UNUSED_TTL_HOURS)
        registration_doc = registration_ref.get(transaction=transaction)
        existing_id = _typed_doc(registration_doc).get("client_id") if registration_doc.exists else None
        if isinstance(existing_id, str) and existing_id:
            client_ref = db.collection("mcp_oauth_clients").document(existing_id)
            client_doc = client_ref.get(transaction=transaction)
            existing = _typed_doc(client_doc) if client_doc.exists else {}
            if (
                existing
                and not existing.get("disabled_at")
                and existing.get("registration_fingerprint") == fingerprint
                and not dynamic_client_is_expired(existing, now)
            ):
                current_expiry = _dynamic_client_expiry(existing) or unused_expiry
                expires_at = max(current_expiry, unused_expiry)
                if expires_at != current_expiry:
                    transaction.update(client_ref, {"expires_at": expires_at})
                    transaction.set(registration_ref, {"client_id": existing_id, "expires_at": expires_at})
                existing.setdefault("id", existing_id)
                return {**existing, "expires_at": expires_at, "reused": True}

        client_id = f"omi-dcr-{secrets.token_urlsafe(24)}"
        client: Dict[str, Any] = {
            "id": client_id,
            "name": resolved_name,
            "registration_mode": DYNAMIC_CLIENT_REGISTRATION_MODE,
            "registration_fingerprint": fingerprint,
            "allowed_redirect_uris": validated_redirect_uris,
            "allowed_redirect_uri_prefixes": [],
            "allowed_resources": [MCP_RESOURCE_URL],
            "allowed_scopes": SUPPORTED_SCOPES,
            "grant_types": resolved_grant_types,
            "token_endpoint_auth_method": "none",
            "client_secret_hash": "",
            "created_at": now,
            "last_used_at": None,
            "expires_at": unused_expiry,
            "disabled_at": None,
        }
        transaction.set(db.collection("mcp_oauth_clients").document(client_id), client)
        transaction.set(registration_ref, {"client_id": client_id, "expires_at": unused_expiry})
        return {**client, "reused": False}

    return _register(transaction)


def touch_dynamic_client(client: Dict[str, Any]) -> bool:
    """Slide a dynamic client's expiry after a successful token response.

    Returns True when a write happened. Writes are throttled to once per
    DYNAMIC_CLIENT_TOUCH_INTERVAL_SECONDS per client; non-dynamic clients are
    never written.
    """
    if client.get("registration_mode") != DYNAMIC_CLIENT_REGISTRATION_MODE:
        return False
    client_id = client.get("id")
    if not isinstance(client_id, str) or not client_id:
        return False
    now = _now()
    last_used_at = client.get("last_used_at")
    if isinstance(last_used_at, datetime) and now - last_used_at < timedelta(
        seconds=DYNAMIC_CLIENT_TOUCH_INTERVAL_SECONDS
    ):
        return False
    expires_at = now + timedelta(days=DYNAMIC_CLIENT_IDLE_TTL_DAYS)
    db.collection("mcp_oauth_clients").document(client_id).set(
        {"last_used_at": now, "expires_at": expires_at}, merge=True
    )
    fingerprint = client.get("registration_fingerprint")
    if isinstance(fingerprint, str) and fingerprint:
        db.collection(DYNAMIC_CLIENT_REGISTRATIONS_COLLECTION).document(fingerprint).set(
            {"client_id": client_id, "expires_at": expires_at}
        )
    return True


def verify_client_secret(client: Dict[str, Any], client_secret: Optional[str]) -> bool:
    if client.get("token_endpoint_auth_method") != "client_secret_post":
        return False
    expected_hash: Any = client.get("client_secret_hash") or ""
    if not expected_hash or not client_secret:
        return False
    return hmac.compare_digest(expected_hash, hash_secret(client_secret))


def verify_client_auth(client: Dict[str, Any], client_secret: Optional[str]) -> bool:
    auth_method: Any = client.get("token_endpoint_auth_method") or "client_secret_post"
    if auth_method == "none":
        return not client_secret
    if auth_method == "client_secret_post":
        return verify_client_secret(client, client_secret)
    return False


def token_endpoint_auth_methods_supported() -> List[str]:
    return list(SUPPORTED_TOKEN_AUTH_METHODS)


def _path_has_unsafe_segment(path: str) -> bool:
    segments = path.split("/")
    for index, segment in enumerate(segments):
        decoded = unquote(segment)
        if decoded in {".", ".."} or "/" in decoded or "\\" in decoded:
            return True
        if decoded == "" and index not in {0, len(segments) - 1}:
            return True
    return False


def _redirect_uri_matches_prefix(redirect_uri: str, prefix: str) -> bool:
    redirect_parts = urlsplit(redirect_uri)
    prefix_parts = urlsplit(prefix)
    redirect_path = redirect_parts.path
    prefix_path = prefix_parts.path
    if (
        redirect_parts.scheme != "https"
        or prefix_parts.scheme != "https"
        or redirect_parts.netloc != prefix_parts.netloc
        or redirect_parts.query
        or redirect_parts.fragment
        or prefix_parts.query
        or prefix_parts.fragment
        or _path_has_unsafe_segment(redirect_path)
        or _path_has_unsafe_segment(prefix_path)
    ):
        return False
    if not prefix_path:
        return False
    if prefix_path.endswith("/"):
        return redirect_path.startswith(prefix_path) and len(redirect_path) > len(prefix_path)
    return redirect_path == prefix_path or redirect_path.startswith(prefix_path + "/")


def _loopback_redirect_matches(redirect_uri: str, registered: str) -> bool:
    """RFC 8252 section 7.3: a native app's loopback redirect may use any port.

    Claude Code and Codex register ``http://localhost/callback`` and then
    listen on a random port, so only scheme, host, path and query must match.
    Applies only when both URIs are plain-HTTP loopback addresses.
    """
    try:
        got = urlsplit(redirect_uri)
        want = urlsplit(registered)
        got.port
        want.port
    except ValueError:
        return False
    if got.scheme != "http" or want.scheme != "http":
        return False
    if got.username or got.password or want.username or want.password or got.fragment:
        return False
    got_host = (got.hostname or "").lower()
    if not got_host or got_host != (want.hostname or "").lower():
        return False
    if not mcp_client_metadata.is_native_loopback_host(got_host):
        return False
    return got.path == want.path and got.query == want.query


def validate_redirect_uri(client: Dict[str, Any], redirect_uri: str) -> bool:
    if urlsplit(redirect_uri).fragment:
        return False
    registered = list(client.get("allowed_redirect_uris") or [])
    if redirect_uri in set(registered):
        return True
    if any(_loopback_redirect_matches(redirect_uri, uri) for uri in registered):
        return True
    return any(
        _redirect_uri_matches_prefix(redirect_uri, prefix)
        for prefix in list(client.get("allowed_redirect_uri_prefixes") or [])
    )


def validate_resource(client: Dict[str, Any], resource: str) -> bool:
    return any(mcp_resource_urls_match(allowed, resource) for allowed in list(client.get("allowed_resources") or []))


def client_id_is_first_party_chatgpt(client_id: object) -> bool:
    """True for the first-party ChatGPT directory client ids (prod and dev)."""
    return isinstance(client_id, str) and client_id in PUBLIC_CHATGPT_CLIENT_IDS


def implied_client_scopes(client_id: object) -> frozenset[str]:
    """Scopes every grant held by ``client_id`` carries, regardless of what it requested.

    First-party ChatGPT grants carry the standard read floor. Grants approved
    before the floor existed (memories.read only) are upgraded on their next
    refresh by ``rotate_refresh_token``, so raising the floor here upgrades
    every live ChatGPT grant within one access-token lifetime, with no
    reconnect. Write and opt-in scopes are never implied.
    """
    if client_id_is_first_party_chatgpt(client_id):
        return CHATGPT_READ_SCOPE_FLOOR.intersection(SUPPORTED_SCOPES)
    return frozenset()


def normalize_scopes(scope: Optional[str], client: Optional[Dict[str, Any]] = None) -> List[str]:
    allowed = set((client or {}).get("allowed_scopes") or SUPPORTED_SCOPES).intersection(SUPPORTED_SCOPES)
    requested = [item for item in (scope or "").split(" ") if item]
    # An omitted scope parameter grants the intersection of the client's
    # allowed READ scopes — write scopes are only ever granted on an explicit
    # request the user sees on the consent screen.
    scopes = requested or sorted(item for item in allowed if item.endswith(".read"))
    if not scopes or any(item not in allowed for item in scopes):
        raise ValueError("Unsupported scope requested")
    # First-party ChatGPT directory clients request only ``memories.read`` while
    # the Connect-an-Agent screens and the hosted tool registry expect the
    # standard read set (conversations, action items, goals), so every
    # authorization from these clients carries the read floor regardless of how
    # narrow the request was: the user approves the widened list on the consent
    # screen, and re-connecting can actually upgrade an older narrow grant.
    # Write and opt-in scopes are never implied here — only an explicit request
    # seen at consent grants those.
    if client_id_is_first_party_chatgpt((client or {}).get("id", "")):
        scopes = sorted(set(scopes) | (set(allowed) & CHATGPT_READ_SCOPE_FLOOR))
    return sorted(set(scopes))


def pkce_s256(code_verifier: str) -> str:
    if not PKCE_ALLOWED_RE.fullmatch(code_verifier or ""):
        raise ValueError("Invalid PKCE verifier")
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def validate_pkce_challenge(code_challenge: Optional[str], code_challenge_method: Optional[str]) -> bool:
    return bool(code_challenge) and code_challenge_method == "S256" and bool(PKCE_ALLOWED_RE.fullmatch(code_challenge))


def _grant_write(
    uid: str, client_id: str, resource: str, scopes: List[str], *, ref: Any, doc: Any, now: datetime
) -> Tuple[Any, Dict[str, Any], Dict[str, Any]]:
    existing: Dict[str, Any] = _typed_doc(doc) if doc.exists else {}
    if existing and (existing.get("revoked_at") or existing.get("status") == "revoked"):
        ref = db.collection("mcp_oauth_grants").document(f"{ref.id}:{uuid.uuid4()}")
        existing = {}
    existing_scopes = set(existing.get("scopes") or [])
    merged_scopes = sorted(existing_scopes.union(scopes))
    data: Dict[str, Any] = {
        "id": ref.id,
        "uid": uid,
        "client_id": client_id,
        "resource": resource,
        "scopes": merged_scopes,
        "updated_at": now,
        "last_used_at": now,
        "revoked_at": None,
        "status": "active",
    }
    if not existing:
        data["created_at"] = now
    return ref, existing, data


def _oauth_memory_grant_ref(uid: str, *, firestore_client: Any = None) -> Any:
    client = firestore_client or db
    return client.collection(f"users/{uid}/{APP_KEY_MEMORY_GRANTS_COLLECTION}").document(APP_KEY_MEMORY_GRANT_DOC_ID)


def _oauth_memory_grant_contract(grant: Dict[str, Any]) -> Dict[str, Any]:
    scopes = [scope for scope in grant.get("scopes") or [] if scope in {"memories.read", "memories.write"}]
    return build_app_key_scope_grant_contract_state(
        consumer=MCP_CONSUMER,
        app_id=cast(str, grant["client_id"]),
        key_id=cast(str, grant["id"]),
        scopes=scopes,
        default_read="memories.read" in scopes,
        archive_read=False,
        write="memories.write" in scopes,
        enabled=True,
    )


def _oauth_memory_grant_entry_is_absent(state: object, grant: Dict[str, Any]) -> bool:
    current = state
    for field in (
        "grants",
        MCP_CONSUMER,
        "apps",
        grant["client_id"],
        "keys",
        grant["id"],
    ):
        if not isinstance(current, dict):
            return False
        if field not in current:
            return True
        current = current[field]
    return False


def _oauth_memory_grant_entry(state: object, grant: Dict[str, Any]) -> Any:
    current = state
    for field in (
        "grants",
        MCP_CONSUMER,
        "apps",
        grant["client_id"],
        "keys",
        grant["id"],
    ):
        if not isinstance(current, dict) or field not in current:
            return None
        current = current[field]
    return current


def _widen_enabled_memory_grant(entry: object, grant: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Union newly consented memory capabilities onto an enabled grant entry.

    A later consent that adds ``memories.read`` or ``memories.write`` must update
    the persisted capability flags. Disabled entries are left untouched so a
    re-consent cannot re-enable a control-plane disable, and ``archive_read``
    is never granted from this path.
    """
    if not isinstance(entry, dict) or entry.get("enabled") is not True:
        return None
    existing_scopes = entry.get("scopes")
    if (
        not isinstance(existing_scopes, list)
        or not all(isinstance(scope, str) and scope for scope in existing_scopes)
        or not isinstance(entry.get("default_read"), bool)
        or not isinstance(entry.get("write"), bool)
    ):
        return None
    desired = [scope for scope in grant.get("scopes") or [] if scope in {"memories.read", "memories.write"}]
    merged_scopes = sorted(set(existing_scopes).union(desired))
    default_read = entry["default_read"] or "memories.read" in desired
    write = entry["write"] or "memories.write" in desired
    if set(merged_scopes) == set(existing_scopes) and default_read == entry["default_read"] and write == entry["write"]:
        return None
    return {"scopes": merged_scopes, "default_read": default_read, "write": write}


def _memory_grant_fields_patch(grant: Dict[str, Any], fields: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "grants": {
            MCP_CONSUMER: {
                "apps": {
                    grant["client_id"]: {
                        "keys": {
                            grant["id"]: fields,
                        }
                    }
                }
            }
        }
    }


def _create_oauth_memory_grant_if_absent(
    transaction: Any, grant_ref: Any, snapshot: Any, grant: Dict[str, Any], *, widen: bool = False
) -> bool:
    if getattr(snapshot, "exists", False):
        state: object = snapshot.to_dict()
        if not _oauth_memory_grant_entry_is_absent(state, grant):
            # Token validation backfill must not rewrite an existing control-plane
            # entry. Only an explicit consent may widen an enabled grant.
            if not widen:
                return False
            patch = _widen_enabled_memory_grant(_oauth_memory_grant_entry(state, grant), grant)
            if patch is None:
                return False
            # Merge only the widened fields so ``enabled`` and ``archive_read`` stay as stored.
            transaction.set(grant_ref, _memory_grant_fields_patch(grant, patch), merge=True)
            return True
    transaction.set(grant_ref, _oauth_memory_grant_contract(grant), merge=True)
    return True


def _ensure_oauth_memory_grant(grant: Dict[str, Any]) -> bool:
    """Create a missing OAuth memory grant without changing control-plane state."""
    client = mcp_auth_client() or db
    grant_ref = _oauth_memory_grant_ref(cast(str, grant["uid"]), firestore_client=client)
    transaction = client.transaction()

    @_typed_transactional
    def _create(transaction: Any) -> bool:
        snapshot = grant_ref.get(transaction=transaction, **mcp_auth_rpc_options())
        return _create_oauth_memory_grant_if_absent(transaction, grant_ref, snapshot, grant)

    with mcp_auth_transaction(client):
        try:
            return _create(transaction)
        except ValueError as error:
            # The SDK can mask a failed begin with "no transaction to roll back",
            # or wrap an exhausted Aborted retry in ValueError.
            cause = error.__cause__ or error.__context__
            if isinstance(cause, (google_api_exceptions.GoogleAPIError, TimeoutError, ConnectionError, grpc.RpcError)):
                raise ServiceUnavailable("OAuth memory grant transaction unavailable") from error
            raise


def _grant_document_id(uid: str, client_id: str, resource: str) -> str:
    # URL-form (CIMD) client ids contain '/' and are invalid Firestore document
    # ids, so only that component is hashed; preregistered client grant ids are
    # byte-for-byte unchanged.
    client_component = hash_secret(client_id) if is_url_form_client_id(client_id) else client_id
    return f"{uid}:{client_component}:{hash_secret(legacy_mcp_resource_url(resource))[:16]}"


def _grant_is_revoked(grant: Dict[str, Any]) -> bool:
    return bool(grant.get("revoked_at") or grant.get("status") == "revoked")


def _grant_recency_key(grant: Dict[str, Any]) -> Any:
    return grant.get("updated_at") or grant.get("created_at") or datetime.min.replace(tzinfo=timezone.utc)


def create_or_update_grant(uid: str, client_id: str, resource: str, scopes: List[str]) -> Dict[str, Any]:
    deterministic_grant_id = _grant_document_id(uid, client_id, resource)
    now = _now()
    ref = db.collection("mcp_oauth_grants").document(deterministic_grant_id)
    ref, existing, data = _grant_write(uid, client_id, resource, scopes, ref=ref, doc=ref.get(), now=now)
    ref.set(data, merge=True)
    grant = {**existing, **data}
    _ensure_oauth_memory_grant(grant)
    return grant


def _authorization_code_write(
    uid: str,
    grant_id: str,
    client_id: str,
    redirect_uri: str,
    resource: str,
    scopes: List[str],
    code_challenge: str,
    *,
    now: datetime,
) -> Dict[str, Any]:
    return {
        "uid": uid,
        "grant_id": grant_id,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "resource": resource,
        "scopes": scopes,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "created_at": now,
        "expires_at": now + timedelta(seconds=AUTH_CODE_TTL_SECONDS),
        "consumed_at": None,
    }


def issue_authorization_code(
    uid: str,
    grant_id: str,
    client_id: str,
    redirect_uri: str,
    resource: str,
    scopes: List[str],
    code_challenge: str,
) -> str:
    raw_code = "omi_code_" + secrets.token_urlsafe(32)
    now = _now()
    db.collection("mcp_oauth_authorization_codes").document(hash_secret(raw_code)).set(
        _authorization_code_write(uid, grant_id, client_id, redirect_uri, resource, scopes, code_challenge, now=now)
    )
    return raw_code


def create_grant_and_authorization_code_if_allowed(
    uid: str,
    client_id: str,
    redirect_uri: str,
    resource: str,
    scopes: List[str],
    code_challenge: str,
) -> Tuple[Dict[str, Any], str]:
    """Atomically fence deletion admission with both OAuth consent writes."""
    deterministic_grant_id = _grant_document_id(uid, client_id, resource)
    deletion_ref = db.collection("account_deletions").document(uid)
    grant_ref = db.collection("mcp_oauth_grants").document(deterministic_grant_id)
    raw_code = "omi_code_" + secrets.token_urlsafe(32)
    code_ref = db.collection("mcp_oauth_authorization_codes").document(hash_secret(raw_code))
    transaction = db.transaction()

    @_typed_transactional
    def _create(transaction: Any) -> Tuple[Dict[str, Any], str]:
        deletion_doc = deletion_ref.get(transaction=transaction)
        deletion_data = _typed_doc(deletion_doc) if deletion_doc.exists else {}
        deletion_status = normalize_account_deletion_status(
            marker_exists=deletion_doc.exists,
            raw_status=deletion_data.get("wipe_status"),
        )
        if account_deletion_blocks_access(deletion_status):
            raise AccountDeletionAccessBlocked(deletion_status or "unknown")

        now = _now()
        grant_doc = grant_ref.get(transaction=transaction)
        current_grant_ref, existing, grant_data = _grant_write(
            uid, client_id, resource, scopes, ref=grant_ref, doc=grant_doc, now=now
        )
        memory_grant_ref = _oauth_memory_grant_ref(uid)
        memory_grant_doc = memory_grant_ref.get(transaction=transaction)
        code_data = _authorization_code_write(
            uid,
            current_grant_ref.id,
            client_id,
            redirect_uri,
            resource,
            scopes,
            code_challenge,
            now=now,
        )
        transaction.set(current_grant_ref, grant_data, merge=True)
        _create_oauth_memory_grant_if_absent(transaction, memory_grant_ref, memory_grant_doc, grant_data, widen=True)
        transaction.set(code_ref, code_data)
        return {**existing, **grant_data}, raw_code

    return _create(transaction)


def consume_authorization_code(
    code: str,
    client_id: str,
    redirect_uri: str,
    resource: str,
    code_verifier: str,
) -> Optional[Dict[str, Any]]:
    ref = db.collection("mcp_oauth_authorization_codes").document(hash_secret(code))
    transaction = db.transaction()

    @_typed_transactional
    def _consume(transaction: Any) -> Optional[Dict[str, Any]]:
        doc = ref.get(transaction=transaction)
        if not doc.exists:
            return None
        data: Dict[str, Any] = _typed_doc(doc)
        expires_at = data.get("expires_at")
        if data.get("consumed_at") or (expires_at and expires_at <= _now()):
            return None
        if (
            data.get("client_id") != client_id
            or data.get("redirect_uri") != redirect_uri
            or not mcp_resource_urls_match(data.get("resource"), resource)
        ):
            return None
        try:
            verifier_challenge = pkce_s256(code_verifier)
        except ValueError:
            return None
        if data.get("code_challenge_method") != "S256" or not hmac.compare_digest(
            data.get("code_challenge") or "", verifier_challenge
        ):
            return None
        transaction.update(ref, {"consumed_at": _now()})
        return data

    return _consume(transaction)


def exchange_authorization_code_for_tokens(
    code: str,
    client_id: str,
    redirect_uri: str,
    resource: Optional[str],
    code_verifier: str,
) -> Optional[Dict[str, Any]]:
    code_ref = db.collection("mcp_oauth_authorization_codes").document(hash_secret(code))
    transaction = db.transaction()

    @_typed_transactional
    def _exchange(transaction: Any) -> Optional[Dict[str, Any]]:
        code_doc = code_ref.get(transaction=transaction)
        if not code_doc.exists:
            return None
        code_data: Dict[str, Any] = _typed_doc(code_doc)
        expires_at = code_data.get("expires_at")
        if code_data.get("consumed_at") or (expires_at and expires_at <= _now()):
            return None
        if (
            code_data.get("client_id") != client_id
            or code_data.get("redirect_uri") != redirect_uri
            # RFC 8707: an omitted resource indicator keeps the audience the code
            # was bound to at consent; only an explicit value must match it,
            # in canonical or legacy ``/sse`` form.
            or (resource is not None and not mcp_resource_urls_match(code_data.get("resource"), resource))
        ):
            return None
        try:
            verifier_challenge = pkce_s256(code_verifier)
        except ValueError:
            return None
        if code_data.get("code_challenge_method") != "S256" or not hmac.compare_digest(
            code_data.get("code_challenge") or "", verifier_challenge
        ):
            return None
        grant_ref = db.collection("mcp_oauth_grants").document(code_data.get("grant_id"))
        grant_doc = grant_ref.get(transaction=transaction)
        grant: Optional[Dict[str, Any]] = _typed_doc(grant_doc) if grant_doc.exists else None
        if not grant or grant.get("revoked_at") or grant.get("status") == "revoked":
            return None
        grant.setdefault("id", code_data.get("grant_id"))
        access_token, refresh_token, access_ref, access_data, refresh_ref, refresh_data, _ = _build_token_pair_writes(
            grant, code_data.get("scopes") or []
        )
        now = _now()
        transaction.update(code_ref, {"consumed_at": now})
        transaction.set(access_ref, access_data)
        transaction.set(refresh_ref, refresh_data)
        transaction.set(grant_ref, {"last_used_at": now}, merge=True)
        return _token_pair_response(access_token, refresh_token, access_data["scopes"])

    return _exchange(transaction)


def _new_access_token() -> str:
    return "omi_oat_" + secrets.token_urlsafe(32)


def _new_refresh_token() -> str:
    return "omi_ort_" + secrets.token_urlsafe(48)


def issue_token_pair(
    grant: Dict[str, Any], scopes: Optional[List[str]] = None, token_family_id: Optional[str] = None
) -> Dict[str, Any]:
    access_token, refresh_token, access_ref, access_data, refresh_ref, refresh_data, grant_ref = (
        _build_token_pair_writes(grant, scopes, token_family_id)
    )
    access_ref.set(access_data)
    refresh_ref.set(refresh_data)
    grant_ref.set({"last_used_at": _now()}, merge=True)
    return _token_pair_response(access_token, refresh_token, access_data["scopes"])


def _build_token_pair_writes(
    grant: Dict[str, Any],
    scopes: Optional[List[str]] = None,
    token_family_id: Optional[str] = None,
) -> Tuple[str, str, Any, OAuthAccessTokenDict, Any, OAuthRefreshTokenDict, Any]:
    now = _now()
    issued_scopes: List[str] = sorted(set(scopes or grant.get("scopes") or []))
    access_token = _new_access_token()
    refresh_token = _new_refresh_token()
    access_id = str(uuid.uuid4())
    refresh_id = str(uuid.uuid4())
    family_id = token_family_id or str(uuid.uuid4())
    access_ref = db.collection("mcp_oauth_access_tokens").document(hash_secret(access_token))
    refresh_ref = db.collection("mcp_oauth_refresh_tokens").document(hash_secret(refresh_token))
    grant_ref = db.collection("mcp_oauth_grants").document(grant["id"])
    access_data: OAuthAccessTokenDict = {
        "id": access_id,
        "grant_id": grant["id"],
        "uid": grant["uid"],
        "client_id": grant["client_id"],
        "resource": grant["resource"],
        "scopes": issued_scopes,
        "created_at": now,
        "expires_at": now + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS),
        "revoked_at": None,
    }
    refresh_data: OAuthRefreshTokenDict = {
        "id": refresh_id,
        "grant_id": grant["id"],
        "token_family_id": family_id,
        "uid": grant["uid"],
        "client_id": grant["client_id"],
        "resource": grant["resource"],
        "scopes": issued_scopes,
        "created_at": now,
        "expires_at": now + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
        "used_at": None,
        "replaced_by": None,
        "revoked_at": None,
        "replay_detected_at": None,
    }
    return access_token, refresh_token, access_ref, access_data, refresh_ref, refresh_data, grant_ref


def _token_pair_response(access_token: str, refresh_token: str, scopes: List[str]) -> Dict[str, Any]:
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "Bearer",
        "expires_in": ACCESS_TOKEN_TTL_SECONDS,
        "scope": " ".join(scopes),
    }


def get_active_grant(grant_id: str) -> Optional[Dict[str, Any]]:
    if not grant_id.strip():
        return None
    client = mcp_auth_client() or db
    doc = mcp_auth_read(client.collection("mcp_oauth_grants").document(grant_id))
    if not doc.exists:
        return None
    data: Dict[str, Any] = _typed_doc(doc)
    if data.get("revoked_at") or data.get("status") == "revoked":
        return None
    return data


def _valid_oauth_scopes(value: object) -> Optional[List[str]]:
    if not isinstance(value, list) or not value:
        return None
    scopes = cast(List[Any], value)
    if any(not isinstance(scope, str) or not scope or scope not in SUPPORTED_SCOPES for scope in scopes):
        return None
    if len(scopes) != len(set(scopes)):
        return None
    return cast(List[str], scopes)


def _nonempty_string(data: Dict[str, Any], field: str) -> Optional[str]:
    value = data.get(field)
    return value if isinstance(value, str) and value.strip() else None


def _is_unexpired(value: object, now: datetime) -> bool:
    if not isinstance(value, datetime):
        return False
    try:
        return value > now
    except (TypeError, ValueError):
        return False


def _validated_access_token_identity(
    data: Dict[str, Any], grant: Dict[str, Any], resource: str, *, now: datetime
) -> Optional[Dict[str, Any]]:
    uid = _nonempty_string(data, "uid")
    client_id = _nonempty_string(data, "client_id")
    grant_id = _nonempty_string(data, "grant_id")
    token_resource = _nonempty_string(data, "resource")
    token_scopes = _valid_oauth_scopes(data.get("scopes"))
    grant_uid = _nonempty_string(grant, "uid")
    grant_client_id = _nonempty_string(grant, "client_id")
    persisted_grant_id = _nonempty_string(grant, "id")
    grant_resource = _nonempty_string(grant, "resource")
    grant_scopes = _valid_oauth_scopes(grant.get("scopes"))
    grant_expires_at = grant.get("expires_at")
    if (
        uid is None
        or client_id is None
        or grant_id is None
        or token_resource is None
        or token_scopes is None
        or grant_uid is None
        or grant_client_id is None
        or persisted_grant_id is None
        or grant_resource is None
        or grant_scopes is None
        or "revoked_at" not in data
        or data.get("revoked_at") is not None
        or not _is_unexpired(data.get("expires_at"), now)
        or grant.get("status") != "active"
        or "revoked_at" not in grant
        or grant.get("revoked_at") is not None
        or (grant_expires_at is not None and not _is_unexpired(grant_expires_at, now))
        # Tokens bound to the legacy /sse audience keep working on both endpoint
        # paths; the token and grant resources must still be the same audience.
        or not mcp_resource_urls_match(token_resource, resource)
        or uid != grant_uid
        or client_id != grant_client_id
        or grant_id != persisted_grant_id
        or token_resource != grant_resource
        or not set(token_scopes).issubset(grant_scopes)
    ):
        return None
    return {
        "uid": uid,
        "auth_type": "oauth",
        "client_id": client_id,
        "resource": token_resource,
        "scopes": token_scopes,
        "grant_id": grant_id,
    }


def _record_grant_last_used(grant_id: str) -> None:
    client = mcp_auth_client() or db
    client.collection("mcp_oauth_grants").document(grant_id).set(
        {"last_used_at": _now()}, merge=True, **mcp_auth_rpc_options()
    )


def validate_access_token(access_token: str, resource: str = MCP_RESOURCE_URL) -> Optional[Dict[str, Any]]:
    if not mcp_cache_integrity.integrity_available():
        # Unsigned cache data can never be trusted — still fail closed.
        raise mcp_token_cache.McpTokenStoreUnavailable("MCP OAuth token cache signing secret unavailable")
    cache_ok = True
    try:
        cached = mcp_token_cache.read_access_token(access_token, resource)
    except mcp_token_cache.McpTokenStoreUnavailable:
        # Redis outage: Firestore is authoritative, so validation degrades to
        # the uncached path — cache read, revocation marker, last-used
        # throttle, and the last_used_at write itself are all skipped while
        # the Firestore grant decides (a write per validated request would be
        # ~150k+ extra Firestore writes/day during a sustained outage).
        # Marker-first revoke ordering shrinks the stale-accept window to
        # Firestore commit latency but does not eliminate it: a marker written
        # just before an in-flight Firestore revoke is unreadable during this
        # outage, so that grant can validate briefly until the write commits.
        cache_ok = False
        cached = None
        logger.warning("MCP OAuth token cache unavailable; validating against Firestore only")
    if cached is not None:
        # A cache hit performs zero Firestore work — no token read, no memory
        # grant, and no last_used_at write.
        return cached
    client = mcp_auth_client() or db
    doc = mcp_auth_read(client.collection("mcp_oauth_access_tokens").document(hash_secret(access_token)))
    if not doc.exists:
        return None
    data: Dict[str, Any] = _typed_doc(doc)
    grant_id = _nonempty_string(data, "grant_id")
    if grant_id is None:
        return None
    if cache_ok:
        try:
            # The revocation marker is written BEFORE the Firestore revoke, so
            # it also catches a grant whose revoke write is still in flight.
            if mcp_token_cache.grant_revocation_marker_exists(grant_id):
                return None
        except mcp_token_cache.McpTokenStoreUnavailable:
            cache_ok = False
            logger.warning("MCP OAuth revocation marker unavailable; validating against Firestore only")
    grant = get_active_grant(grant_id)
    if not grant:
        return None
    identity = _validated_access_token_identity(data, grant, resource, now=_now())
    if identity is None:
        return None
    _ensure_oauth_memory_grant(grant)
    if cache_ok:
        try:
            expires_at = data.get("expires_at")
            if isinstance(expires_at, datetime):
                mcp_token_cache.fill_access_token(
                    access_token, identity, expires_at.timestamp(), index_ttl_seconds=ACCESS_TOKEN_TTL_SECONDS
                )
            # A revoke that landed during the Firestore reads or the fill must
            # deny this request too — the marker is re-checked before crediting.
            if mcp_token_cache.grant_revocation_marker_exists(grant_id):
                return None
            if mcp_token_cache.claim_last_used_write(access_token):
                _record_grant_last_used(grant_id)
        except mcp_token_cache.McpTokenStoreUnavailable:
            cache_ok = False
            logger.warning("MCP OAuth token cache became unavailable mid-validation; serving Firestore result")
    return identity


def rotate_refresh_token(
    refresh_token: str,
    client_id: str,
    resource: Optional[str],
    scope: Optional[str] = None,
    *,
    on_outcome: Optional[Callable[[str], None]] = None,
) -> Optional[Dict[str, Any]]:
    """Rotate atomically; report a committed outcome without coupling to metrics."""
    ref = db.collection("mcp_oauth_refresh_tokens").document(hash_secret(refresh_token))
    replay_grant_id: Optional[str] = None
    grace_grant_id: Optional[str] = None

    @_typed_transactional
    def _rotate(transaction: Any) -> Optional[Dict[str, Any]]:
        nonlocal replay_grant_id, grace_grant_id
        # A failed commit must not leak its outcome into the next attempt.
        replay_grant_id = grace_grant_id = None
        doc = ref.get(transaction=transaction)
        if not doc.exists:
            return None
        data: Dict[str, Any] = _typed_doc(doc)
        now = _now()
        expires_at = data.get("expires_at")
        grant_ref = db.collection("mcp_oauth_grants").document(data.get("grant_id"))
        grant_doc = grant_ref.get(transaction=transaction)
        grant: Optional[Dict[str, Any]] = _typed_doc(grant_doc) if grant_doc.exists else None
        if (
            data.get("client_id") != client_id
            # RFC 8707: an omitted resource indicator keeps the token family's
            # stored audience; only an explicit value must match it, in
            # canonical or legacy ``/sse`` form.
            or (resource is not None and not mcp_resource_urls_match(data.get("resource"), resource))
            or data.get("revoked_at")
            or (expires_at and expires_at <= now)
            or not grant
            or grant.get("revoked_at")
            or grant.get("status") == "revoked"
        ):
            return None
        grant.setdefault("id", data.get("grant_id"))
        replay_grace = False
        if data.get("used_at") or data.get("replaced_by"):
            used_at = data.get("used_at")
            replay_grace = (
                isinstance(used_at, datetime) and 0 <= (now - used_at).total_seconds() <= MCP_OAUTH_REPLAY_GRACE_SECONDS
            )
            if replay_grace and int(data.get("replay_reissue_count") or 0) >= MCP_OAUTH_REPLAY_REISSUE_LIMIT:
                # The window bounds duration; this bound caps how many durable
                # pairs one replayed token can mint before the grant is treated
                # as hostile and revoked.
                replay_grace = False
            if not replay_grace:
                replay_grant_id = data.get("grant_id")
                # Record intent only. Revoke AFTER the mandatory Redis marker
                # so an outage cannot leave a cached token on a revoked grant.
                transaction.set(ref, {"replay_detected_at": now}, merge=True)
                return None
        # Server-side scope upgrade: a grant from a client with implied scopes
        # (first-party ChatGPT's read floor) that predates them gains them here,
        # on the grant and on the rotated token family, so older narrow grants
        # get the full read set without the user reconnecting.
        implied = implied_client_scopes(client_id)
        family_scopes = set(data.get("scopes") or []) | implied
        grant_scopes = set(grant.get("scopes") or [])
        try:
            requested_scopes: List[str] = (
                normalize_scopes(scope, {"allowed_scopes": sorted(family_scopes)}) if scope else sorted(family_scopes)
            )
        except ValueError:
            return None
        requested_scopes = sorted(set(requested_scopes) | implied)
        if not set(requested_scopes).issubset(family_scopes):
            return None
        if not implied.issubset(grant_scopes):
            upgraded_grant_scopes = sorted(grant_scopes | implied)
            grant["scopes"] = upgraded_grant_scopes
            transaction.set(grant_ref, {"scopes": upgraded_grant_scopes, "scopes_upgraded_at": now}, merge=True)
        (
            access_token,
            new_refresh_token,
            access_ref,
            access_data,
            refresh_ref,
            refresh_data,
            _,
        ) = _build_token_pair_writes(grant, requested_scopes, data.get("token_family_id"))
        transaction.set(access_ref, access_data)
        transaction.set(refresh_ref, refresh_data)
        if replay_grace:
            # Keep the original used_at: repeated reissues never extend grace.
            # Increment the per-source-token reissue count in the same
            # transaction so concurrent replays cannot each stay under the cap.
            transaction.set(
                ref,
                {"replayed_at": now, "replay_reissue_count": int(data.get("replay_reissue_count") or 0) + 1},
                merge=True,
            )
            grace_grant_id = data.get("grant_id")
        else:
            transaction.update(ref, {"used_at": now, "replaced_by": hash_secret(new_refresh_token)})
        transaction.set(grant_ref, {"last_used_at": now}, merge=True)
        return _token_pair_response(access_token, new_refresh_token, requested_scopes)

    # Typed-unbound fix: every loop exit either breaks with a result or re-raises,
    # so None can never actually flow out of the retry loop.
    token_pair: Optional[Dict[str, Any]] = None
    for attempt in range(3):
        try:
            # Disable the SDK's same-transaction Aborted retries; this boundary
            # owns the three-attempt budget and always starts a fresh object.
            token_pair = _rotate(db.transaction(max_attempts=1))
            break
        except (InvalidArgument, Aborted, ServiceUnavailable, DeadlineExceeded, ValueError) as error:
            # Firestore wraps exhausted Aborted commits in ValueError.
            transient = error.__cause__ if isinstance(error, ValueError) else error
            if not (
                (transient is not None and is_expired_transaction_error(transient))
                or isinstance(transient, (Aborted, ServiceUnavailable, DeadlineExceeded))
            ):
                raise
            if attempt == 2:
                raise RefreshRotationUnavailable("MCP OAuth refresh rotation unavailable") from error
            logger.warning(
                "MCP OAuth refresh rotation retry attempt=%d error=%s", attempt + 1, type(transient).__name__
            )
            time.sleep((0.1, 0.3)[attempt])
    outcome = "rotated" if token_pair else "invalid"
    if replay_grant_id:
        # Grant document ids embed uid and client ids can embed account data;
        # log stable hashes for correlation without identifying material.
        logger.warning(
            "MCP OAuth refresh replay revoke client_id=%s grant_id=%s",
            hash_secret(str(client_id))[:16],
            hash_secret(replay_grant_id)[:16],
        )
        revoke_grant(replay_grant_id, replay_detected=True)
        outcome = "replay_revoked"
    elif grace_grant_id:
        logger.warning(
            "MCP OAuth refresh replay grace reissue client_id=%s grant_id=%s",
            hash_secret(str(client_id))[:16],
            hash_secret(grace_grant_id)[:16],
        )
        outcome = "replay_grace_reissued"
    if on_outcome is not None:
        on_outcome(outcome)
    return token_pair


def revoke_grant(grant_id: str, replay_detected: bool = False) -> None:
    now = _now()
    # Marker + cache purge happen BEFORE the Firestore write and are
    # mandatory: if Redis cannot take the marker, the revoke fails closed —
    # no success is reported while a stale cached token could be served once
    # Redis recovers. A marker written before a later purge failure still
    # blocks every cached entry for the grant.
    mcp_token_cache.invalidate_grant(grant_id, marker_ttl_seconds=ACCESS_TOKEN_TTL_SECONDS)
    db.collection("mcp_oauth_grants").document(grant_id).set(
        {"revoked_at": now, "status": "revoked", "replay_detected": replay_detected}, merge=True
    )
    for collection_name in ("mcp_oauth_access_tokens", "mcp_oauth_refresh_tokens"):
        docs = db.collection(collection_name).where("grant_id", "==", grant_id).stream()
        for doc in docs:
            doc.reference.set({"revoked_at": now}, merge=True)


def list_user_grants(uid: str) -> List[Dict[str, Any]]:
    docs = db.collection("mcp_oauth_grants").where("uid", "==", uid).stream()
    grants: List[Dict[str, Any]] = []
    for doc in docs:
        data: Dict[str, Any] = _typed_doc(doc)
        data.setdefault("id", doc.id)
        grants.append(data)
    grants.sort(key=_grant_recency_key, reverse=True)
    deduped: List[Dict[str, Any]] = []
    seen_indexes: Dict[Tuple[str, str], int] = {}
    for grant in grants:
        key = (
            str(grant.get("client_id") or ""),
            legacy_mcp_resource_url(str(grant.get("resource") or "")),
        )
        existing_index = seen_indexes.get(key)
        if existing_index is None:
            seen_indexes[key] = len(deduped)
            deduped.append(grant)
            continue
        current = deduped[existing_index]
        if _grant_is_revoked(current) and not _grant_is_revoked(grant):
            deduped[existing_index] = grant
    for grant in deduped:
        # A live grant's next token carries its client's implied read floor
        # (``rotate_refresh_token``), so list it that way: a stored grant that
        # predates a wider floor is not "missing" access a reconnect must add.
        implied = implied_client_scopes(grant.get("client_id"))
        if implied and not _grant_is_revoked(grant):
            grant["scopes"] = sorted(set(grant.get("scopes") or []) | implied)
    deduped.sort(key=_grant_recency_key, reverse=True)
    return deduped


def revoke_user_grant(uid: str, grant_id: str) -> bool:
    doc = db.collection("mcp_oauth_grants").document(grant_id).get()
    if not doc.exists:
        return False
    data: Dict[str, Any] = _typed_doc(doc)
    if data.get("uid") != uid:
        return False
    equivalents = []
    for candidate in db.collection("mcp_oauth_grants").where("uid", "==", uid).stream():
        candidate_data: Dict[str, Any] = _typed_doc(candidate)
        if (
            candidate_data.get("client_id") == data.get("client_id")
            and mcp_resource_urls_match(candidate_data.get("resource"), data.get("resource"))
            and not _grant_is_revoked(candidate_data)
        ):
            equivalents.append(candidate.id)
    for equivalent_id in equivalents:
        revoke_grant(equivalent_id)
    return True


def delete_user_oauth_credentials(uid: str) -> None:
    """Revoke and remove every OAuth credential and authorization code for a user."""
    grants = list(db.collection("mcp_oauth_grants").where("uid", "==", uid).stream())
    for grant in grants:
        grant_id = grant.id
        revoke_grant(grant_id)
        for collection_name in ("mcp_oauth_access_tokens", "mcp_oauth_refresh_tokens"):
            for token in db.collection(collection_name).where("grant_id", "==", grant_id).stream():
                token.reference.delete()
        grant.reference.delete()
    codes = list(db.collection("mcp_oauth_authorization_codes").where("uid", "==", uid).stream())
    for code in codes:
        code.reference.delete()
