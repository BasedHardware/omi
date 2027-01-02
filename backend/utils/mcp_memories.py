from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from utils.memory.product_authorization import ProductAuthorizationContext

ACTIVITY_TAGS = {
    'activity',
    'focus',
    'screen',
    'screen_activity',
    'rewind',
    'distraction',
    'distracted',
}

ACTIVITY_PREFIXES = (
    'focused on ',
    'distracted on ',
    'viewing ',
)


@dataclass(frozen=True)
class McpVerifiedAuth:
    """Server-verified MCP identity/scope payload for future memory memory reads.

    Existing MCP API-key dependencies return only uid and remain unchanged. This
    helper type is deliberately fake-injectable so REST/OAuth/SSE call sites can
    adopt it only after they can supply stable app/key identity and verified
    scopes from persisted MCP key scopes or OAuth token introspection.
    """

    uid: str
    app_id: Optional[str] = None
    key_id: Optional[str] = None
    scopes: tuple[str, ...] = ()


MCP_MEMORY_DEFAULT_MEMORY_READ_SURFACE = 'mcp_default_memory_read'
MCP_MEMORY_DEFAULT_MEMORY_WRITE_SURFACE = 'mcp_default_memory_write'


def build_mcp_default_memory_read_context(auth: McpVerifiedAuth) -> ProductAuthorizationContext:
    """Build the MCP memory default-memory authorization context.

    This function does not grant access by itself. Missing app/key identity or a
    missing `memories.read` scope is carried into the shared app/key/scope
    authorization seam, which fails closed with deterministic reasons. Archive is
    never enabled by this default-read context.
    """

    return ProductAuthorizationContext(
        uid=auth.uid,
        consumer='mcp',
        surface=MCP_MEMORY_DEFAULT_MEMORY_READ_SURFACE,
        app_id=auth.app_id,
        key_id=auth.key_id,
        scopes=tuple(scope for scope in auth.scopes if scope in {'memories.read', 'memories.write'}),
    )


def build_mcp_default_memory_write_context(auth: McpVerifiedAuth) -> ProductAuthorizationContext:
    """Build the MCP memory write authorization context.

    Mirrors the read context but carries a distinct surface for observability so
    write mutations can be attributed separately. Missing app/key identity or a
    missing `memories.write` scope is carried into the shared app/key/scope grant
    seam, which fails closed with deterministic reasons.
    """

    return ProductAuthorizationContext(
        uid=auth.uid,
        consumer='mcp',
        surface=MCP_MEMORY_DEFAULT_MEMORY_WRITE_SURFACE,
        app_id=auth.app_id,
        key_id=auth.key_id,
        scopes=tuple(scope for scope in auth.scopes if scope in {'memories.read', 'memories.write'}),
    )


def parse_mcp_datetime(value: Any, field_name: str) -> Optional[datetime]:
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        # Hosted MCP arguments are raw JSON: an epoch number must be a typed
        # argument error, not an AttributeError surfacing as an internal failure.
        raise ValueError(f"Invalid {field_name} format: expected an ISO 8601 string.")
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as e:
        raise ValueError(f"Invalid {field_name} format: '{value}'. Expected ISO 8601.") from e


def parse_sync_timestamp(value: Optional[str], field_name: str) -> Optional[datetime]:
    """Parse ``updated_since``-style ISO 8601 input that MUST carry a timezone.

    A naive timestamp would silently adopt the server's local zone and shift
    the incremental feed window, so it is rejected rather than coerced. A
    present-but-empty value is likewise rejected — treating it as absent would
    silently turn a sync request into an unfiltered one.
    """
    if value is not None and not str(value).strip():
        raise ValueError(f"Invalid {field_name} format: empty value. Expected ISO 8601 with a timezone offset.")
    parsed = parse_mcp_datetime(value, field_name)
    if parsed is None:
        return None
    if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
        raise ValueError(f"Invalid {field_name} format: '{value}'. Expected ISO 8601 with an explicit timezone offset.")
    return parsed


def parse_mcp_int(value: Any, field_name: str, *, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        parsed = default
    else:
        try:
            parsed = int(value)
        except (TypeError, ValueError) as e:
            raise ValueError(f"Invalid {field_name}: expected integer.") from e
    return max(minimum, min(parsed, maximum))


def parse_optional_mcp_bool(value: Any, field_name: str) -> Optional[bool]:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {'true', '1', 'yes'}:
            return True
        if normalized in {'false', '0', 'no'}:
            return False
    raise ValueError(f"Invalid {field_name}: expected boolean.")


def parse_mcp_bool(value: Any, field_name: str, *, default: bool) -> bool:
    if value is None:
        return default
    parsed = parse_optional_mcp_bool(value, field_name)
    return default if parsed is None else parsed


def memory_timestamp(value: Any) -> Optional[float]:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.timestamp()
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except ValueError:
            return None
    return None


def is_activity_memory(memory: Dict[str, Any]) -> bool:
    tags_value: Any = memory.get('tags') or []
    tags = {str(tag).lower() for tag in tags_value}
    if tags.intersection(ACTIVITY_TAGS):
        return True

    source = str(memory.get('source') or memory.get('source_type') or '').lower()
    if source in ACTIVITY_TAGS:
        return True

    content = str(memory.get('content') or '').strip().lower()
    return any(content.startswith(prefix) for prefix in ACTIVITY_PREFIXES)


def is_sensitive_memory(memory: Dict[str, Any]) -> bool:
    level = str(memory.get('data_protection_level') or '').lower()
    return bool(level and level not in {'standard', 'none'})


def filter_and_sort_memories(
    memories: List[Dict[str, Any]],
    *,
    reviewed: Optional[bool] = None,
    manually_added: Optional[bool] = None,
    include_activity: bool = False,
    include_sensitive: bool = True,
    updated_after: Optional[datetime] = None,
    sort: str = 'scoring_desc',
    categories: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    category_set = {c for c in categories} if categories else None
    filtered: List[Dict[str, Any]] = []
    updated_after_ts = memory_timestamp(updated_after) if updated_after else None
    for memory in memories:
        if category_set is not None:
            mem_category = memory.get('category')
            mem_category = getattr(mem_category, 'value', mem_category)
            if mem_category not in category_set:
                continue
        if reviewed is not None and bool(memory.get('reviewed')) != reviewed:
            continue
        if manually_added is not None and bool(memory.get('manually_added')) != manually_added:
            continue
        if not include_activity and is_activity_memory(memory):
            continue
        if not include_sensitive and is_sensitive_memory(memory):
            continue
        if updated_after_ts is not None:
            updated_at = memory_timestamp(memory.get('updated_at'))
            if updated_at is None or updated_at < updated_after_ts:
                continue
        filtered.append(memory)

    if sort == 'created_desc':
        filtered.sort(key=lambda item: memory_timestamp(item.get('created_at')) or float('-inf'), reverse=True)
    elif sort == 'updated_desc':
        filtered.sort(key=lambda item: memory_timestamp(item.get('updated_at')) or float('-inf'), reverse=True)
    elif sort == 'manual_first':
        filtered.sort(
            key=lambda item: (
                bool(item.get('manually_added')),
                memory_timestamp(item.get('updated_at')) or memory_timestamp(item.get('created_at')) or float('-inf'),
            ),
            reverse=True,
        )

    return filtered
