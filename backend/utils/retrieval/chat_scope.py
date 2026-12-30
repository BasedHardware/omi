"""Verified private attachments set a default target. Explicit timeframes stay mandatory."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from typing import Any, Dict, Optional, Tuple

from models.chat import PageContext


def build_chat_scope(context: Optional[PageContext]) -> Optional[Dict[str, Any]]:
    """Return a tool-facing scope dict, or None when there is no attachment or timeframe."""
    if context is None:
        return None

    scope: Dict[str, Any] = {}
    ctx_id = context.id if isinstance(context.id, str) else ""
    if context.type == "conversation" and ctx_id.strip():
        scope["conversation_id"] = ctx_id.strip()
        if isinstance(context.title, str):
            scope["title"] = context.title[:300]
    start_date = context.start_date if isinstance(context.start_date, str) else ""
    end_date = context.end_date if isinstance(context.end_date, str) else ""
    if start_date.strip():
        scope["start_date"] = start_date.strip()
    if end_date.strip():
        scope["end_date"] = end_date.strip()

    return scope or None


# A recap-page or week scope spans at least one full day; a single-day scope is under 24 hours.
_MULTI_DAY_SCOPE = timedelta(hours=24)


def is_multi_day_scope(scope: Optional[Dict[str, Any]]) -> bool:
    """True when the scope's timeframe covers more than one local day."""
    if not scope:
        return False
    start, start_err = _parse_iso_dt(scope.get('start_date') if isinstance(scope.get('start_date'), str) else None)
    end, end_err = _parse_iso_dt(scope.get('end_date') if isinstance(scope.get('end_date'), str) else None)
    if start_err or end_err or start is None or end is None:
        return False
    return end - start >= _MULTI_DAY_SCOPE


def render_chat_scope(scope: Optional[Dict[str, Any]], *, recaps_tool: bool = False) -> str:
    """Server-authored routing only. Record content belongs in the untrusted user part.

    ``recaps_tool`` says get_daily_recaps_tool is offered this turn; a multi-day timeframe then routes
    the model to the per-day recaps before conversation retrieval.
    """
    if not scope or not any(scope.get(key) for key in ('conversation_id', 'start_date', 'end_date')):
        return ''
    parts = []
    if scope.get('conversation_id'):
        if scope.get('start_date') or scope.get('end_date'):
            parts.append('Answer only from the attached conversation within the specified timeframe.')
        else:
            parts.append(
                'Use the attached conversation as the default target for reads and user-requested edits. '
                'Only search other records when the user asks for them.'
            )
    dates = {key: scope[key] for key in ('start_date', 'end_date') if scope.get(key)}
    if dates:
        parts.append('Respect the attached timeframe: ' + json.dumps(dates))
        if recaps_tool and not scope.get('conversation_id') and is_multi_day_scope(scope):
            parts.append(
                'This timeframe spans several days. Call get_daily_recaps_tool first to read one recap per day; '
                'use conversation tools only for detail the recaps lack or for days listed as missing a recap.'
            )
    return '\n'.join(parts)


def _parse_iso_dt(value: Optional[str]) -> Tuple[Optional[datetime], Optional[str]]:
    if not value:
        return None, None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        return None, f"Invalid date format: {value} ({e})"
    if dt.tzinfo is None:
        return None, (
            "Date must include timezone in YYYY-MM-DDTHH:MM:SS+HH:MM form "
            f"(e.g. '2024-01-19T15:00:00-08:00'): {value}"
        )
    return dt, None


def apply_chat_scope_dates(
    scope: Optional[Dict[str, Any]],
    start_date: Optional[str],
    end_date: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Intersect tool dates with chat_scope dates.

    Returns ``(start_date, end_date, error)``. Scope wins when the tool omits a bound;
    when both are set, the intersection is used (max start, min end).
    """
    if not scope:
        return start_date, end_date, None

    scope_start = scope.get("start_date")
    scope_end = scope.get("end_date")
    if not scope_start and not scope_end:
        return start_date, end_date, None

    tool_start_dt, err = _parse_iso_dt(start_date)
    if err:
        return None, None, err
    tool_end_dt, err = _parse_iso_dt(end_date)
    if err:
        return None, None, err
    scope_start_dt, err = _parse_iso_dt(scope_start if isinstance(scope_start, str) else None)
    if err:
        return None, None, f"chat_scope start_date: {err}"
    scope_end_dt, err = _parse_iso_dt(scope_end if isinstance(scope_end, str) else None)
    if err:
        return None, None, f"chat_scope end_date: {err}"

    starts = [d for d in (tool_start_dt, scope_start_dt) if d is not None]
    ends = [d for d in (tool_end_dt, scope_end_dt) if d is not None]
    final_start = max(starts) if starts else None
    final_end = min(ends) if ends else None
    if final_start is not None and final_end is not None and final_start > final_end:
        return None, None, "Requested date range is outside the active chat timeframe scope."

    return (
        final_start.isoformat() if final_start else None,
        final_end.isoformat() if final_end else None,
        None,
    )


def chat_scope_from_config(configurable: Any) -> Optional[Dict[str, Any]]:
    """Mandatory filters only. The raw attachment remains the turn's default read/edit target."""
    if not isinstance(configurable, dict):
        return None
    scope = configurable.get("chat_scope")
    if not isinstance(scope, dict) or not scope:
        return None
    target = scope.get('conversation_id')
    if (
        target
        and not scope.get('start_date')
        and not scope.get('end_date')
        and not configurable.get('public_shared_conversation_chat')
        and configurable.get('verified_attachment') == (configurable.get('user_id'), target)
    ):
        return None
    return scope


CONVERSATION_SCOPE_BLOCKS_TOOL = (
    "Error: Chat is scoped to a single conversation. "
    "Use get_conversations_tool or search_conversations_tool for that conversation; "
    "this tool cannot read outside that conversation."
)


def conversation_scope_block(config: Any) -> Optional[str]:
    """Block cross-record tools when the attachment is a hard boundary."""
    configurable = config.get("configurable") if isinstance(config, dict) else None
    scope = chat_scope_from_config(configurable)
    if scope and scope.get("conversation_id"):
        return CONVERSATION_SCOPE_BLOCKS_TOOL
    return None
