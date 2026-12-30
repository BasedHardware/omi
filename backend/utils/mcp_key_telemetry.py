"""MCP key lifecycle telemetry: made, then first used.

``MCP Key Created`` is one row per key made; ``MCP Key First Used`` is one row
on the key's first successful authentication. Together they count keys that
were made but never used, per agent (config.mcp_agents). Kept apart from
``utils.mcp_analytics`` so the REST auth dependencies can import it without
loading the MCP tool registry. Properties are closed enums and bounded ints.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

from config.mcp_agents import agent_for_key_name, bounded_agent
from utils.executors import postprocess_executor, submit_with_context
from utils.product_telemetry import emit_product_event

logger = logging.getLogger(__name__)

MCP_KEY_CREATED = "MCP Key Created"
MCP_KEY_FIRST_USED = "MCP Key First Used"
MCP_KEY_FIRST_USED_MAX_HOURS = 24 * 365


def emit_mcp_key_created(*, uid: str, key_name: object) -> None:
    """One row per MCP key made, labeled by the agent its name says it is for."""
    if not uid:
        return
    emit_product_event(
        uid=uid,
        event=MCP_KEY_CREATED,
        properties={"agent": agent_for_key_name(key_name), "source_platform": "mcp"},
    )


def mcp_key_first_used_properties(
    auth_data: Optional[Mapping[str, Any]], *, now: Optional[datetime] = None
) -> Optional[dict[str, Any]]:
    """Properties for ``MCP Key First Used``, or None when this was not a first use."""
    if not auth_data or auth_data.get("first_use") is not True:
        return None
    created_at = auth_data.get("key_created_at")
    hours: Optional[int] = None
    if isinstance(created_at, datetime):
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        elapsed = ((now or datetime.now(timezone.utc)) - created_at).total_seconds() / 3600
        hours = max(0, min(int(elapsed), MCP_KEY_FIRST_USED_MAX_HOURS))
    return {
        "agent": bounded_agent(auth_data.get("agent")),
        "hours_since_created": hours if hours is not None else -1,
        "source_platform": "mcp",
    }


def _retire_superseded_app_keys(uid: str, key_id: str) -> None:
    import database.mcp_api_key as mcp_api_key_db

    mcp_api_key_db.retire_superseded_app_keys(uid, key_id)


def _cleanup_expired_unclaimed_mcp_keys(uid: str, key_ids: tuple[str, ...]) -> None:
    import database.mcp_api_key as mcp_api_key_db

    mcp_api_key_db.cleanup_expired_unclaimed_mcp_keys(uid, key_ids)


def schedule_expired_mcp_key_cleanup(uid: str, key_ids: Sequence[str]) -> None:
    """Queue best-effort deletion of expired unclaimed MCP keys off the request path."""
    ids = tuple(dict.fromkeys(key_id for key_id in key_ids if isinstance(key_id, str) and key_id))
    if not uid or not ids:
        return
    try:
        submit_with_context(postprocess_executor, _cleanup_expired_unclaimed_mcp_keys, uid=uid, key_ids=ids)
    except Exception as exc:  # noqa: BLE001 - background cleanup must fail open
        logger.warning("expired mcp key cleanup scheduling failed error=%s", type(exc).__name__)


def schedule_mcp_key_first_used(auth_data: Optional[Mapping[str, Any]]) -> None:
    """Queue first-use telemetry and app-key retirement off the request path."""
    if not auth_data:
        return
    properties = mcp_key_first_used_properties(auth_data)
    uid = auth_data.get("user_id")
    if properties is None or not isinstance(uid, str) or not uid:
        return
    try:
        submit_with_context(
            postprocess_executor, emit_product_event, uid=uid, event=MCP_KEY_FIRST_USED, properties=properties
        )
    except Exception as exc:  # noqa: BLE001 - optional telemetry must fail open
        logger.warning("mcp key first-use scheduling failed error=%s", type(exc).__name__)
    key_id = auth_data.get("key_id")
    if properties["agent"] not in ("manual_key", "unknown") and isinstance(key_id, str) and key_id:
        try:
            submit_with_context(postprocess_executor, _retire_superseded_app_keys, uid=uid, key_id=key_id)
        except Exception as exc:  # noqa: BLE001 - retirement must fail open; client load() retries
            logger.warning("mcp key retirement scheduling failed error=%s", type(exc).__name__)
