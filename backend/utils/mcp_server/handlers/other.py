"""Remaining read-side tool handlers: X posts, goals, chat, people, screen, daily summaries."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import logging
import time
from typing import Any, Dict, List, Optional, Tuple, TypedDict

from google.api_core.exceptions import DeadlineExceeded, FailedPrecondition

import database.chat as chat_db
import database.daily_summaries as daily_summaries_db
import database.goals as goals_db
import database.screen_activity as screen_activity_db
import database.users as users_db
from database._client import db
from database.conversation_markers import ConversationMarkersUnavailable
from database.person_aliases import normalized_person_alias
import database.vector_db as vector_db
import database.x_posts as x_posts_db
from config.llm_spend import pinecone_enabled
from utils.memory.product_authorization import (
    ProductAuthorizationContext,
    authorize_memory_external_default_memory_read,
)
from utils.conversations import recap_cards
from utils.mcp_data import clean_chat_message, clean_person, clean_screen_activity_row
from utils.mcp_memories import parse_mcp_bool, parse_mcp_int
from utils.daily_summary_read_contract import redact_daily_summary_memories_dict, summary_read_payload
from utils.other.list_budget import (
    LIST_READ_DEFAULT_BUDGET_SECONDS,
    LIST_READ_DEFAULT_MAX_DOCUMENTS,
    ListReadBudget,
    ListReadBudgetExhausted,
)
from utils.other.recap_window import LOOKBACK, parse_utc
from utils.mcp_dates import local_date_window, localize_timestamps, resolve_timezone, offset_timestamp
from utils.mcp_server.constants import (
    MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS,
    MCP_SCREEN_ACTIVITY_OBSERVATION_GAP_SECONDS,
    MCP_SCREEN_ACTIVITY_TOP_TITLES,
)
from utils.mcp_server.cursors import (
    decode_cursor,
    encode_cursor,
    keyset_position,
    offset_page,
    resolve_offset_cursor,
)
from utils.mcp_server.errors import ToolExecutionError, raise_screen_activity_index_error
from utils.mcp_server.helpers import list_fields
from utils.mcp_server.payloads import admitted_row_count, tool_response_serialized_chars
from utils.retrieval.token_overlap import rank_by_overlap

logger = logging.getLogger(__name__)

_LEXICAL_X_POST_SCAN = 200
_SHORTENED_MESSAGE_SUFFIX = '... [message shortened]'


# Stored recaps can span up to seven days back.
_LONGEST_RECAP_SPAN = timedelta(days=7)


def _mcp_can_read_memories(auth_context: Optional[ProductAuthorizationContext]) -> bool:
    """Return True only when the MCP caller holds memories.read and an active memory read grant."""
    if auth_context is None:
        return False
    if 'memories.read' not in auth_context.scopes:
        return False
    if not auth_context.app_id or not auth_context.key_id:
        return False
    try:
        return bool(authorize_memory_external_default_memory_read(auth_context, db_client=db).allowed)
    except Exception as exc:
        logger.warning(f"MCP daily summary memory grant check failed closed: {type(exc).__name__}")
        return False


def search_x_posts(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    query = arguments.get("query")
    if not query:
        raise ToolExecutionError("query is required")
    try:
        limit = parse_mcp_int(arguments.get("limit"), "limit", default=10, minimum=1, maximum=100)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)

    timezone_name = arguments.get("timezone")
    zone = resolve_timezone(uid, timezone_name) if timezone_name is not None else None
    if pinecone_enabled():
        matches = vector_db.find_similar_x_posts(uid, query, limit=limit)
        if not matches:
            return {"posts": []}
        score_map = {str(m['post_id']): m.get('score', 0) for m in matches}
        posts = x_posts_db.get_x_posts_by_ids(uid, [m['post_id'] for m in matches])
    else:
        # Pinecone Exit: rank the newest posts by query-term coverage (bounded read, no embedding).
        recent = x_posts_db.get_x_posts(uid, limit=_LEXICAL_X_POST_SCAN)
        ranked = rank_by_overlap(str(query), recent, lambda post: post.get('text'), limit=limit)
        if not ranked:
            return {"posts": []}
        score_map = {str(post.get('id')): score for post, score in ranked}
        posts = [post for post, _score in ranked]
    results: List[Dict[str, Any]] = []
    for p in posts:
        results.append(
            {
                "id": p.get("id"),
                "text": p.get("text"),
                "kind": p.get("kind"),
                "created_at": p.get("created_at"),
                "relevance_score": round(score_map.get(str(p.get("id")), 0), 4),
            }
        )
    results.sort(key=lambda x: x.get("relevance_score", 0), reverse=True)
    result = {"posts": results}
    return localize_timestamps(result, zone) if zone is not None else result


def get_x_posts(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    try:
        limit = parse_mcp_int(arguments.get("limit"), "limit", default=50, minimum=1, maximum=200)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    timezone_name = arguments.get("timezone")
    zone = resolve_timezone(uid, timezone_name) if timezone_name is not None else None
    kind = arguments.get("kind")
    posts = x_posts_db.get_x_posts(uid, limit=limit, kind=kind)
    results = [
        {"id": p.get("id"), "text": p.get("text"), "kind": p.get("kind"), "created_at": p.get("created_at")}
        for p in posts
    ]
    result = {"posts": results}
    return localize_timestamps(result, zone) if zone is not None else result


def get_goals(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    try:
        include_inactive = parse_mcp_bool(arguments.get("include_inactive"), "include_inactive", default=False)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    return {"goals": goals_db.get_all_goals(uid, include_inactive=include_inactive)}


def get_chat_messages(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
    *,
    max_response_chars: Optional[int] = None,
) -> Dict[str, Any]:
    try:
        limit = parse_mcp_int(arguments.get("limit"), "limit", default=50, minimum=1, maximum=200)
        offset = parse_mcp_int(arguments.get("offset"), "offset", default=0, minimum=0, maximum=100000)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    filters: Dict[str, Any] = {}
    offset = resolve_offset_cursor(arguments, kind="get_chat_messages", uid=uid, filters=filters, offset=offset)
    # The backend scans visible offsets, which can exceed the default document allowance.
    budget = ListReadBudget(
        deadline_monotonic=time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS,
        max_documents=offset + LIST_READ_DEFAULT_MAX_DOCUMENTS,
    )
    try:
        fetched = chat_db.get_messages(uid, limit=limit + 1, offset=offset, budget=budget)
        budget.check()
    except (ConversationMarkersUnavailable, ListReadBudgetExhausted, DeadlineExceeded) as exc:
        raise ToolExecutionError(
            'Chat messages temporarily unavailable. Retry shortly.', code=-32009, http_status=503
        ) from exc
    page, consumed, has_more = offset_page(fetched, limit)
    messages = [clean_chat_message(m) for m in page]

    def build(count: int) -> Dict[str, Any]:
        result: Dict[str, Any] = {"messages": messages[:count]}
        if has_more or count < consumed:
            result["next_cursor"] = encode_cursor(
                kind="get_chat_messages",
                uid=uid,
                position={"offset": offset + count},
                filters=filters,
            )
        return result

    if max_response_chars is None:
        return build(consumed)
    result = build(admitted_row_count(consumed, build, max_response_chars))
    # Only a first message too large on its own is still over the budget here: shorten it so paging moves on.
    text = messages[0]["text"] if messages else ""
    while text and (size := tool_response_serialized_chars(result)) > max_response_chars:
        text = text[: int(len(text) * 0.95 * max_response_chars / size)]
        messages[0]["text"] = text + _SHORTENED_MESSAGE_SUFFIX
    return result


def get_people(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    people = list(users_db.get_people(uid))

    from database.generation_sources import clean_account

    def source(person):
        receipt = person.get('speech_sample_source')
        if isinstance(receipt, dict):
            cid = receipt.get('conversation_id')
            if isinstance(cid, str) and cid and '/' not in cid:
                return cid
        return None

    ids = {cid for person in people if (cid := source(person))}
    try:
        whole = recap_cards.whole_ids(uid, sorted(ids), lambda row: not row.get('is_locked'))
        # Only the last sample has a receipt. Older quotes need an account-wide proof.
        pooled = any(
            len(samples) > 1 or source(person) is None
            for person in people
            if (samples := person.get('speech_sample_transcripts'))
        )
        clean = pooled and clean_account(uid, raise_on_unavailable=True)
    except ConversationMarkersUnavailable as exc:
        raise ToolExecutionError('People temporarily unavailable.', code=-32009, http_status=503) from exc
    result = []
    for person in people:
        samples = person.get('speech_sample_transcripts') or []
        if len(samples) > 1 and not clean:
            person = {**person, 'speech_sample_transcripts': samples[-1:]}
        cid = source(person)
        allow = cid in whole if cid else clean and not person.get('speech_sample_source')
        result.append(clean_person(person, allow_sample=allow))
    return {'people': result}


def _required_person_id(arguments: Dict[str, Any]) -> str:
    person_id = arguments.get("person_id")
    if not isinstance(person_id, str) or not person_id.strip():
        raise ToolExecutionError("person_id is required", code=-32602)
    return person_id.strip()


def rename_person(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
    *,
    expected_chat_state: dict | None = None,
) -> Dict[str, Any]:
    """Correct a recognised person's display name, retaining the prior one as an alias."""
    person_id = _required_person_id(arguments)
    name = arguments.get("name")
    if not isinstance(name, str):
        raise ToolExecutionError("name is required", code=-32602)
    normalized_name = normalized_person_alias(name)
    if normalized_name is None:
        raise ToolExecutionError("name must contain 1 to 128 characters", code=-32602)
    updated = (
        users_db.update_person(uid, person_id, normalized_name, expected_chat_state=expected_chat_state)
        if expected_chat_state is not None
        else users_db.update_person(uid, person_id, normalized_name)
    )
    if not updated:
        raise ToolExecutionError("Person not found", code=-32001, http_status=404)
    # Deliberately no transcript samples in the response: a correction does not
    # need them and returning them would widen what this scope discloses.
    return {"success": True, "person": {"id": person_id, "name": normalized_name}}


def dismiss_person(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    """Soft-dismiss a false-positive person: preserved in storage and in exports."""
    person_id = _required_person_id(arguments)
    if not users_db.dismiss_person(uid, person_id):
        raise ToolExecutionError("Person not found", code=-32001, http_status=404)
    return {"success": True, "person_id": person_id, "dismissed": True}


_SCREEN_ACTIVITY_GROUP_BY = frozenset({"none", "app", "hour", "day"})


def _screen_activity_timestamp(value: Any) -> Optional[datetime]:
    """Parse the stored 'YYYY-MM-DD HH:MM:SS.mmm' timestamp for bucketing."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _screen_activity_bucket_key(row: Dict[str, Any], group_by: str, *, iso_offset: bool = False) -> str:
    if group_by == "app":
        return row.get("appName") or "Unknown"
    timestamp = str(row.get("timestamp") or "")
    if group_by == "day":
        return timestamp[:10]
    parsed = _screen_activity_timestamp(timestamp)
    return (
        parsed.replace(minute=0, second=0, microsecond=0).isoformat()
        if iso_offset and parsed and parsed.tzinfo
        else timestamp[:13] + ":00"
    )


def _screen_activity_bucket_label(key: str, group_by: str) -> Dict[str, Any]:
    if group_by == "app":
        return {"app": key}
    if group_by == "day":
        return {"day": key}
    return {"hour": key}


class _ScreenActivityBucket(TypedDict):
    count: int
    estimated_observation_seconds: int
    first_seen: Any
    last_seen: Any
    titles: Counter[str]
    intervals: List[Tuple[datetime, datetime]]


def _observation_union_seconds(intervals: List[Tuple[datetime, datetime]]) -> int:
    seconds = 0.0
    tail: Optional[datetime] = None
    for start, end in sorted(intervals):
        if tail is None or start > tail:
            seconds += (end - start).total_seconds()
        elif end > tail:
            seconds += (end - tail).total_seconds()
        tail = max(tail, end) if tail is not None else end
    return int(seconds)


def _screen_activity_buckets(
    rows: List[Dict[str, Any]],
    group_by: str,
    seed_row: Optional[Dict[str, Any]] = None,
    *,
    iso_offset: bool = False,
) -> List[Dict[str, Any]]:
    """Group one page of rows into count/duration/top-title buckets.

    ``estimated_observation_seconds`` credits whole seconds between consecutive
    rows on each device that share the same bucket AND app, capped at
    ``MCP_SCREEN_ACTIVITY_OBSERVATION_GAP_SECONDS`` per gap: it is the span
    covered by observed captures, never a measure of actual usage duration.
    The raw interval union caps credits so overlapping devices cannot inflate
    elapsed coverage. ``seed_row`` retains the legacy helper's continuation seam.
    """
    buckets: Dict[str, _ScreenActivityBucket] = {}
    previous: Dict[str, Tuple[str, str, Optional[datetime]]] = {}
    if seed_row is not None:
        device = str(seed_row.get('clientDeviceId') or seed_row.get('deviceName') or 'unknown')
        previous[device] = (
            _screen_activity_bucket_key(seed_row, group_by, iso_offset=iso_offset),
            seed_row.get("appName") or "Unknown",
            _screen_activity_timestamp(seed_row.get("timestamp")),
        )
    for row in rows:
        device = str(row.get('clientDeviceId') or row.get('deviceName') or 'unknown')
        previous_key, previous_app, previous_ts = previous.get(device, ('', '', None))
        app = row.get("appName") or "Unknown"
        timestamp = row.get("timestamp")
        parsed_ts = _screen_activity_timestamp(timestamp)
        key = _screen_activity_bucket_key(row, group_by, iso_offset=iso_offset)
        bucket = buckets.get(key)
        if bucket is None:
            bucket = _ScreenActivityBucket(
                count=0,
                estimated_observation_seconds=0,
                first_seen=timestamp,
                last_seen=timestamp,
                titles=Counter(),
                intervals=[],
            )
            buckets[key] = bucket
        bucket["count"] += 1
        bucket["last_seen"] = timestamp
        title = row.get("windowTitle")
        if title:
            bucket["titles"][title] += 1
        if previous_ts is not None and previous_key == key and previous_app == app and parsed_ts is not None:
            # Legacy timestamps without an offset represent UTC, including seed rows.
            previous_ts = (
                previous_ts.replace(tzinfo=timezone.utc)
                if previous_ts.tzinfo is None
                else previous_ts.astimezone(timezone.utc)
            )
            parsed_ts = (
                parsed_ts.replace(tzinfo=timezone.utc)
                if parsed_ts.tzinfo is None
                else parsed_ts.astimezone(timezone.utc)
            )
            gap = (parsed_ts - previous_ts).total_seconds()
            if 0 <= gap <= MCP_SCREEN_ACTIVITY_OBSERVATION_GAP_SECONDS:
                bucket["estimated_observation_seconds"] += int(gap)
                bucket["intervals"].append((previous_ts, parsed_ts))
        previous[device] = (key, app, parsed_ts)

    results: List[Dict[str, Any]] = []
    for key, bucket in buckets.items():
        top_titles = sorted(bucket["titles"].items(), key=lambda item: (-item[1], item[0]))[
            :MCP_SCREEN_ACTIVITY_TOP_TITLES
        ]
        results.append(
            {
                **_screen_activity_bucket_label(key, group_by),
                "count": bucket["count"],
                "estimated_observation_seconds": min(
                    bucket["estimated_observation_seconds"], _observation_union_seconds(bucket["intervals"])
                ),
                "top_titles": [{"title": title, "count": count} for title, count in top_titles],
                "first_seen": bucket["first_seen"],
                "last_seen": bucket["last_seen"],
            }
        )
    if group_by == "app":
        results.sort(key=lambda item: (-item["count"], item["app"]))
    else:
        results.sort(key=lambda item: item[group_by])
    return results


def get_screen_activity(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    start, end, zone = local_date_window(
        uid, arguments.get('start_date'), arguments.get('end_date'), arguments.get('timezone')
    )
    app = arguments.get("app")
    if app is not None and not isinstance(app, str):
        raise ToolExecutionError("app must be a string", code=-32602)
    try:
        summary = parse_mcp_bool(arguments.get("summary"), "summary", default=False)
        limit = parse_mcp_int(arguments.get("limit"), "limit", default=200, minimum=1, maximum=1000)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    group_by = arguments.get("group_by") or "none"
    if group_by not in _SCREEN_ACTIVITY_GROUP_BY:
        raise ToolExecutionError("Invalid group_by. Expected one of: none, app, hour, day.", code=-32602)
    return screen_activity_core(
        uid,
        start=start,
        end=end,
        app=app,
        summary=summary,
        group_by=group_by,
        limit=limit,
        cursor_token=arguments.get("cursor"),
        cursor_kind="get_screen_activity",
        timezone_name=str(zone),
        timestamp_format=arguments.get("timestamp_format"),
        use_iso_offset=arguments.get("timezone") is not None,
        max_response_chars=MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS,
    )


def screen_activity_core(
    uid: str,
    *,
    start: Optional[datetime],
    end: Optional[datetime],
    app: Optional[str],
    summary: bool,
    group_by: str,
    limit: int,
    cursor_token: Optional[str] = None,
    cursor_kind: str,
    timezone_name: str = "UTC",
    timestamp_format: Optional[str] = None,
    use_iso_offset: bool = False,
    max_response_chars: Optional[int] = None,
) -> Dict[str, Any]:
    """Shared screen-activity read for the MCP tool and the REST endpoint.

    ``cursor_kind`` binds the keyset cursor to the calling surface. Callers
    validate/parse their own inputs (dates arrive as datetimes; REST always
    passes ``group_by="none"``). ``max_response_chars`` caps a row page's
    serialized size; the cursor then resumes after the last emitted row.
    """
    zone = resolve_timezone(uid, timezone_name)
    if timestamp_format not in (None, "legacy", "iso_offset"):
        raise ToolExecutionError("timestamp_format must be legacy or iso_offset", code=-32602)
    use_iso_offset = use_iso_offset or timestamp_format == "iso_offset" or timezone_name != "UTC"
    if start and end and start > end:
        raise ToolExecutionError("start_date must be on or before end_date", code=-32602)
    if summary and group_by != "none":
        raise ToolExecutionError("summary=true cannot be combined with group_by other than 'none'.", code=-32602)
    if summary and group_by == "none":
        # The legacy aggregate path is unchanged: one bounded scan with
        # explicit coverage, no cursor (a cursor here could never resume).
        if cursor_token is not None:
            raise ToolExecutionError("cursor is not supported with summary=true.", code=-32602)
        if app:
            grouped = screen_activity_core(
                uid,
                start=start,
                end=end,
                app=app,
                summary=False,
                group_by='app',
                limit=limit,
                cursor_kind=cursor_kind,
                timezone_name=timezone_name,
                use_iso_offset=use_iso_offset,
            )
            return {
                'apps': {
                    bucket['app']: {
                        'count': bucket['count'],
                        'first_seen': bucket['first_seen'],
                        'last_seen': bucket['last_seen'],
                        'window_titles': [entry['title'] for entry in bucket['top_titles']],
                    }
                    for bucket in grouped['buckets']
                },
                'total_screenshots': sum(bucket['count'] for bucket in grouped['buckets']),
                'coverage': grouped['coverage'],
            }
        try:
            summary_result = screen_activity_db.get_screen_activity_summary(uid, start_date=start, end_date=end)
            return localize_timestamps(summary_result, zone) if use_iso_offset else summary_result
        except FailedPrecondition as e:
            raise_screen_activity_index_error(e)

    if group_by != 'none':
        cap = screen_activity_db.SCREEN_ACTIVITY_SUMMARY_ROW_LIMIT
        try:
            rows = screen_activity_db.get_screen_activity(
                uid, start_date=start, end_date=end, app_filter=app, limit=cap + 1
            )
        except FailedPrecondition as exc:
            raise_screen_activity_index_error(exc)
        truncated = len(rows) > cap
        rows = rows[:cap]
        localized = (
            [{**row, 'timestamp': offset_timestamp(row.get('timestamp'), zone)} for row in rows]
            if use_iso_offset
            else rows
        )
        buckets = _screen_activity_buckets(localized, group_by, iso_offset=use_iso_offset)
        return {
            'group_by': group_by,
            'buckets': buckets,
            **(
                {'note': 'cursor ignored; aggregate covers queried synced observations'}
                if cursor_token is not None
                else {}
            ),
            'timezone': str(zone),
            'coverage': {
                'row_limit': cap,
                'scanned_count': len(rows),
                'truncated': truncated,
                'complete_window': False,
                'query_complete': not truncated,
                'capture_completeness': 'unknown',
                'devices': screen_activity_db.observed_device_coverage(localized),
                'first_observed_at': localized[0].get('timestamp') if localized else None,
                'last_observed_at': localized[-1].get('timestamp') if localized else None,
            },
            'aggregation_scope': 'bounded_window' if truncated else 'whole_window',
        }

    filters = {
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "app": app,
        "group_by": group_by,
        **({"timezone": timezone_name} if timezone_name != "UTC" else {}),
    }
    after = None
    if cursor_token is not None:
        position = decode_cursor(cursor_token, kind=cursor_kind, uid=uid, filters=filters)
        after = keyset_position(position)
    try:
        rows, has_more = screen_activity_db.get_screen_activity_page(
            uid,
            start_date=start,
            end_date=end,
            app_filter=app,
            limit=limit,
            after=after,
        )
    except FailedPrecondition as e:
        raise_screen_activity_index_error(e)

    cleaned = [clean_screen_activity_row(r) for r in rows]

    def build(count: int) -> Dict[str, Any]:
        result: Dict[str, Any] = {"screen_activity": cleaned[:count]}
        if count < len(rows) or (has_more and rows):
            last = rows[count - 1]
            result["next_cursor"] = encode_cursor(
                kind=cursor_kind,
                uid=uid,
                position={
                    "ts": str(last.get("timestamp") or ""),
                    "id": str(last.get("id") or ""),
                    "app": last.get("appName"),
                },
                filters=filters,
            )
        if count < len(rows):
            result["has_more"] = True
            result["truncated_by"] = "response_size"
        return localize_timestamps(result, zone) if use_iso_offset else result

    if max_response_chars is None:
        return build(len(rows))
    return build(admitted_row_count(len(rows), build, max_response_chars))


DAILY_FIELDS = tuple(
    (
        "id date status timezone covered_by_date headline overview day_emoji created_at window_start window_end generated_at "
        "covers_until coverage_basis read_contract_version action_items_coverage stats highlights action_items unresolved_questions "
        "decisions_made knowledge_nuggets locations conversation_refs memories_learned memories_learned_count memories_learned_coverage"
    ).split()
)


def get_daily_summaries(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
    *,
    max_response_chars: Optional[int] = None,
) -> Dict[str, Any]:
    deadline = time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS
    try:
        return _list_daily_summaries(uid, arguments, auth_context, max_response_chars, deadline)
    except (ConversationMarkersUnavailable, ListReadBudgetExhausted, DeadlineExceeded) as exc:
        # A missing recap becomes a status stub. Failed verification must never look like a missing day.
        raise ToolExecutionError(
            'Daily summaries temporarily unavailable. Retry shortly.', code=-32009, http_status=503
        ) from exc


def _list_daily_summaries(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext],
    max_response_chars: Optional[int],
    deadline: float,
) -> Dict[str, Any]:
    try:
        limit = parse_mcp_int(arguments.get("limit"), "limit", default=30, minimum=1, maximum=100)
        offset = parse_mcp_int(arguments.get("offset"), "offset", default=0, minimum=0, maximum=100000)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    start_date = arguments.get('start_date')
    end_date = arguments.get('end_date')
    _start, _end, zone = local_date_window(uid, start_date, end_date, arguments.get('timezone'))
    filters = {'start': start_date, 'end': end_date, **({'timezone': str(zone)} if arguments.get('timezone') else {})}
    fields = list_fields(arguments.get('fields'), DAILY_FIELDS)
    if fields is not None:
        filters['fields'] = fields
    offset = resolve_offset_cursor(arguments, kind='get_daily_summaries', uid=uid, filters=filters, offset=offset)
    # Only the ordered scan reads skipped summaries and their source markers.
    skipped = 0 if start_date and end_date else offset
    budget = ListReadBudget(deadline_monotonic=deadline, max_documents=LIST_READ_DEFAULT_MAX_DOCUMENTS + 2 * skipped)
    if start_date and end_date:
        # Offsets count calendar days when a bounded window is requested, so a
        # missing record cannot disappear between two generated summaries.
        last = datetime.strptime(end_date, '%Y-%m-%d').date()
        first = datetime.strptime(start_date, '%Y-%m-%d').date()
        available = max(0, (last - first).days + 1 - offset)
        dates = [(last - timedelta(days=offset + index)).isoformat() for index in range(min(limit, available))]
        rows_by_date = {
            date: daily_summaries_db.get_daily_summary_by_date(uid, date, read_budget=budget) for date in dates
        }
        later_windows = {
            date: window for date, row in rows_by_date.items() if (window := _generated_recap_start(row)) is not None
        }
        today = datetime.now(zone).date()
        looked_ahead = False
        page = []
        include_memories: Optional[bool] = None
        for date in dates:
            budget.check()
            row = rows_by_date[date]
            day_start, day_end, _ = local_date_window(uid, date, date, str(zone))
            assert day_start is not None and day_end is not None
            if row:
                if include_memories is None:
                    include_memories = _mcp_can_read_memories(auth_context)
                page.append(
                    _mcp_daily_summary_payload(
                        uid, row, str(zone), day_start, day_end, include_memories=include_memories, read_budget=budget
                    )
                )
                continue
            stored = daily_summaries_db.get_daily_summary_generation_status(uid, date, read_budget=budget)
            status = stored.get('status') if isinstance(stored, dict) else None
            stub = {'date': date, 'generated_at': None, 'timezone': str(zone)}
            date_key = datetime.strptime(date, '%Y-%m-%d').date()
            if status not in {'pending', 'failed', 'no_recordings'}:
                if date_key >= today:
                    status = 'pending'
                elif daily_summaries_db.get_day_recording_count(uid, day_start, day_end, read_budget=budget) == 0:
                    status = 'no_recordings'
                else:
                    horizon = (date_key + _LONGEST_RECAP_SPAN + timedelta(days=1)).isoformat()
                    if not looked_ahead and horizon > dates[0]:
                        # Page rows already cover all in-page candidates. Fetch
                        # the eight dates beyond the newest row once.
                        newest = datetime.strptime(dates[0], '%Y-%m-%d').date()
                        ahead = daily_summaries_db.get_daily_summaries(
                            uid,
                            limit=8,
                            start_date=(newest + timedelta(days=1)).isoformat(),
                            end_date=(newest + _LONGEST_RECAP_SPAN + timedelta(days=1)).isoformat(),
                            read_budget=budget,
                        )
                        later_windows |= {
                            candidate['date']: start
                            for candidate in ahead
                            if candidate.get('date') and (start := _generated_recap_start(candidate)) is not None
                        }
                        looked_ahead = True
                    covered = min(
                        (
                            other
                            for other, start in later_windows.items()
                            if date < other <= horizon and start < day_end
                        ),
                        default=None,
                    )
                    if covered is not None:
                        status = 'covered_by_later_recap'
                        stub['covered_by_date'] = covered
                    else:
                        status = 'pending_next_recap' if today - date_key <= LOOKBACK else 'not_generated'
            page.append({**stub, 'status': status})
        has_more = available > limit
        consumed = len(dates)
    else:
        fetched = daily_summaries_db.get_daily_summaries(
            uid, limit=limit + 1, offset=offset, start_date=start_date, end_date=end_date, read_budget=budget
        )
        budget.check()
        raw_page, consumed, has_more = offset_page(fetched, limit)
        include_memories = _mcp_can_read_memories(auth_context) if raw_page else False
        page = [
            _mcp_daily_summary_payload(uid, row, str(zone), include_memories=include_memories, read_budget=budget)
            for row in raw_page
        ]
    budget.check()
    if fields is not None:
        keep = {"date", *(fields or ["id", "status"])}
        page = [{key: value for key, value in row.items() if key in keep} for row in page]
    localized = localize_timestamps(page, zone)

    def build(count: int) -> Dict[str, Any]:
        # Every page entry advances the offset by one unit (a summary row, or
        # one calendar day in a bounded window), so a prefix resumes at +count.
        result: Dict[str, Any] = {'daily_summaries': localized[:count]}
        if count < len(localized):
            result['has_more'] = True
            result['truncated_by'] = 'response_size'
            position = offset + count
        elif has_more:
            position = offset + consumed
        else:
            return result
        result['next_cursor'] = encode_cursor(
            kind='get_daily_summaries', uid=uid, position={'offset': position}, filters=filters
        )
        return result

    if max_response_chars is None:
        return build(len(localized))
    return build(admitted_row_count(len(localized), build, max_response_chars))


def _generated_recap_start(row: Optional[Dict[str, Any]]) -> Optional[datetime]:
    if row and row.get('status') in (None, 'generated'):
        return parse_utc(row.get('window_start'))
    return None


def _mcp_daily_summary_payload(
    uid: str,
    row: Dict[str, Any],
    zone: str,
    day_start: Optional[datetime] = None,
    day_end: Optional[datetime] = None,
    *,
    read_budget: ListReadBudget,
    include_memories: bool = False,
) -> Dict[str, Any]:
    payload = summary_read_payload(row)
    payload['timezone'] = zone
    since_last = row.get('window_start')
    stats = payload['stats']
    if since_last:
        stats['conversation_count_basis'] = 'non_discarded_started_in_recap_window'
    if day_start is None and row.get('date'):
        day_start, day_end, _ = local_date_window(uid, row['date'], row['date'], zone)
    if day_start is not None and day_end is not None:
        count = daily_summaries_db.get_day_recording_count(uid, day_start, day_end, read_budget=read_budget)
        if since_last:
            stats['conversations_started_in_local_day'] = count
        else:
            stats['total_conversations'] = count
            stats['conversation_count_basis'] = 'non_discarded_started_in_local_day'
    if not include_memories:
        payload = redact_daily_summary_memories_dict(payload, keep_empty_list=False)
    return payload


def process_recent_conversations(uid, arguments, auth_context=None):
    from utils.conversations.demand_processing import process_recent

    if set(arguments) - {'hours', 'limit'}:
        raise ToolExecutionError('Only hours and limit are accepted', code=-32602)
    try:
        return process_recent(uid, hours=arguments.get('hours', 6), limit=arguments.get('limit', 20))
    except (ValueError, PermissionError) as error:
        raise ToolExecutionError(str(error), code=-32602) from error
