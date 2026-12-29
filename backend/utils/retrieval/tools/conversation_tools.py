"""
Tools for accessing user conversations.
"""

from datetime import datetime, timezone
from html import escape
from typing import Any, Dict, List, Optional, Set, Tuple, cast
import contextvars
import threading

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool  # type: ignore[reportUnknownVariableType]  # langchain @tool decorator partially typed

import database.conversations as conversations_db
import database.users as users_db
import database.vector_db as vector_db
from config.lexical_recall import lexical_recall_enabled
from config.llm_spend import pinecone_enabled
from database.auth import get_user_name
from models.other import Person
from utils.conversation_page_cursor import query_scope
from utils.conversations import history_gate
from utils.conversations.factory import deserialize_conversation
from utils.conversations.summary_selection import select_primary_summary
from utils.speakers.display import display_participants
from utils.conversations.mcp_transcript_search import (
    ChatTranscriptSearch,
    chat_transcript_coverage_note,
    chat_transcript_excerpts,
    merge_chat_conversation_ids,
    search_chat_transcript_chunks,
)
from utils.conversations.render import conversation_to_citation_card, conversations_to_string
from utils.conversations.search import (
    conversation_matches_date_range,
    keyword_search_conversation_ids,
    parse_exact_conversation_reference,
)
from utils.metrics import OMI_CHAT_SEARCH_TOOL_OUTCOMES_TOTAL
from utils.observability.fallback import record_fallback
from utils.retrieval.chat_scope import apply_chat_scope_dates, chat_scope_from_config
from utils.retrieval.turn_refs import register_record_ref
from utils.retrieval.lexical_recall import conversation_missing_words, keyword_result_header
from utils.retrieval.safety import AgentSafetyGuard
from utils.retrieval.tool_services.transcript_search import search_saved_transcripts_text
from utils.retrieval.transcript_recall import begin_transcript_recall
import logging
from utils.model_text import (
    DisplayClock,
    ELAPSED_LEGEND,
    UNTRUSTED_LEGEND,
    format_date,
    format_span,
    lookup_failed,
    none_found,
    truncation_note,
    untrusted_block,
    withheld_note,
)
from utils.user_clock import clock_for_turn
from utils.conversations.transcript_for_llm import owner_safe_transcript_segments

logger = logging.getLogger(__name__)

# Import agent_config_context for fallback config access
try:
    from utils.retrieval.agentic import agent_config_context
except ImportError:
    # Fallback if import fails
    agent_config_context = contextvars.ContextVar('agent_config', default=None)


def _agent_config() -> Optional[Dict[str, Any]]:
    """Retrieve the agent config dict from the context var, or None if unset."""
    try:
        return agent_config_context.get()
    except LookupError:
        return None


def _scoped_conversation_fetch(
    uid: str,
    conversation_id: str,
    *,
    start_dt: Optional[datetime],
    end_dt: Optional[datetime],
    include_discarded: bool = False,
    statuses: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Load one owned conversation and enforce the same visibility filters as list fetch."""
    if not uid or '/' in conversation_id or not conversation_id.isprintable():
        return [], 'No accessible conversation found.'
    # Prefer get_conversations_by_id so missing stored `id` is backfilled from the doc key
    # (same as list/search hydration); get_conversation alone can silently drop those rows.
    convs = conversations_db.get_conversations_by_id(uid, [conversation_id], include_discarded=True)
    conv = convs[0] if convs else None
    if not conv or conv.get('id') != conversation_id or conv.get('deleted'):
        return [], none_found('conversations', f"for scoped conversation {conversation_id}")
    if conv.get('is_locked', False) or history_gate.hides(uid, conv):
        return [], (
            withheld_note(
                count=1,
                subject='conversations',
                reason='locked on the current plan',
                how_to_access='Upgrade your plan to access them.',
            )
            + '\n'
            + none_found('conversations', f"for scoped conversation {conversation_id}")
        )
    if not include_discarded and conv.get('discarded', False):
        return [], (
            withheld_note(count=1, subject='conversations', reason='discarded')
            + '\n'
            + none_found('conversations', f"for scoped conversation {conversation_id}")
        )
    if statuses:
        raw_status = conv.get('status')
        status_val = getattr(raw_status, 'value', raw_status)
        if status_val is None or str(status_val) not in statuses:
            return [], f"No accessible conversation found for scoped id {conversation_id}."
    start_ts = start_dt.timestamp() if start_dt is not None else None
    end_ts = end_dt.timestamp() if end_dt is not None else None
    if start_ts is not None or end_ts is not None:
        if not conversation_matches_date_range(conv, start_ts, end_ts):
            return [], (
                f"Scoped conversation {conversation_id} is outside the active chat timeframe. "
                "Ask the user to clear or widen the timeframe, or pick that conversation alone."
            )
    return [conv], None


ATTACHED_TRANSCRIPT_CHARS = 10_000


def load_attached_conversation(configurable: Dict[str, Any]) -> str:
    """Read the owner's current product row. Never trust page labels or parse refs from its contents."""
    scope = configurable['chat_scope']
    uid, target = configurable.get('user_id'), scope['conversation_id']
    if not uid:
        return ''
    start, end, error = apply_chat_scope_dates(scope, None, None)
    if error:
        return ''
    rows, _ = _scoped_conversation_fetch(
        uid,
        target,
        start_dt=datetime.fromisoformat(start) if start else None,
        end_dt=datetime.fromisoformat(end) if end else None,
    )
    if not rows:
        return ''
    row = rows[0]
    clock = clock_for_turn(configurable, uid)
    when = format_span(row.get('started_at') or row.get('created_at'), row.get('finished_at'), clock)
    segments, note = owner_safe_transcript_segments(row.get('transcript_segments') or [])
    speakers = display_participants(segments)
    lines = [
        f'ref: conversations/{target}',
        f'when: {when}',
        f"title: {(row.get('structured') or {}).get('title') or ''}",
        f'summary: {select_primary_summary(row).content}',
        'transcript:',
    ]
    if note:
        lines.append(note)
    remaining = ATTACHED_TRANSCRIPT_CHARS
    for index, segment in enumerate(segments):
        line = f"{speakers.label(segment)}: {segment['text']}"
        if len(line) > remaining:
            lines.append(
                f'[Transcript truncated: showing {index} of {len(segments)} segments. '
                'Call get_conversations_tool(include_transcript=true) for full transcript.]'
            )
            break
        lines.append(line)
        remaining -= len(line) + 1
    body = escape('\n'.join(lines), quote=False)
    return f'<attached_conversation untrusted_data="true">\n{body}\n</attached_conversation>'


# A wide date range ("analyze my last 30 days") can match hundreds of conversations. Feeding all of
# them to the chat model floods its context, so it freezes or refuses with "that's quite a bit of
# information to process at once" (#4927). Bound both the count and the raw size of what we return.
MAX_CONVERSATIONS_FOR_LLM = 100
MAX_RESULT_CHARS = 60000


def _parse_exact_search_reference(query: str) -> Optional[str]:
    return parse_exact_conversation_reference(query)


def _cap_conversations_for_llm(conversations: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int, bool]:
    """Keep at most ``MAX_CONVERSATIONS_FOR_LLM`` conversations for the chat model.

    The DB returns conversations newest-first, so this keeps the most recent ones. Returns
    ``(capped_list, total_found, truncated)`` where ``truncated`` is True when some were dropped.
    """
    total_found = len(conversations)
    if total_found > MAX_CONVERSATIONS_FOR_LLM:
        return conversations[:MAX_CONVERSATIONS_FOR_LLM], total_found, True
    return list(conversations), total_found, False


def _date_scope(start_dt: Optional[datetime], end_dt: Optional[datetime], clock: DisplayClock) -> str:
    if start_dt and end_dt:
        return f"between {format_date(start_dt, clock)} and {format_date(end_dt, clock)}"
    if start_dt:
        return f"after {format_date(start_dt, clock)}"
    if end_dt:
        return f"before {format_date(end_dt, clock)}"
    return "in the requested scope"


def _withheld_conversation_notes(locked: int = 0, discarded: int = 0) -> str:
    notes = [
        withheld_note(
            count=locked,
            subject='conversations',
            reason='locked on the current plan',
            how_to_access='Upgrade your plan to access them.',
        ),
        withheld_note(count=discarded, subject='conversations', reason='discarded'),
    ]
    return '\n'.join(note for note in notes if note)


def _owner_safe_conversation_rows(
    conversations: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Copy rows for transcript excerpt rebuilding after applying the shared owner gate."""
    safe_rows: List[Dict[str, Any]] = []
    owner_notes: Dict[str, str] = {}
    for conversation in conversations:
        copied = dict(conversation)
        segments = conversation.get('transcript_segments') or []
        safe_segments, owner_note = owner_safe_transcript_segments(
            [segment for segment in segments if isinstance(segment, dict)]
        )
        copied['transcript_segments'] = safe_segments
        safe_rows.append(copied)
        if owner_note and conversation.get('id'):
            owner_notes[str(conversation['id'])] = owner_note
    return safe_rows, owner_notes


def _bounded_result(result: str, total_found: int, truncated: bool, *, already_bounded: bool = False) -> str:
    """Apply a hard size budget and, when the range was truncated, append a note telling the model
    to summarize what it has and offer to narrow, so it answers instead of freezing (#4927)."""
    if not already_bounded and len(result) > MAX_RESULT_CHARS:
        # Cut at a conversation boundary when possible so a record is not split mid-way.
        clipped = result[:MAX_RESULT_CHARS]
        boundary = clipped.rfind("\nConversation #")
        result = clipped[:boundary] if boundary > 0 else clipped
        truncated = True
    if truncated:
        shown = result.count('Conversation #')
        note = truncation_note(
            shown=shown,
            total=total_found if total_found >= shown else None,
            unit='conversations',
            how_to_get_more='Narrow the date range or request a specific topic for more detail.',
            cut=total_found <= shown,
        )
        if note:
            result += '\n\n' + note
    return result


# Citation [k] resolves to conversations_collected[k - 1]. Tool calls in one model turn run on
# executor threads that share that list, so numbering a record and appending its card is one step.
_collected_conversations_lock = threading.Lock()


def _render_addressable_conversations(conversations, *, configurable, admitted_ids=None, **render_options) -> str:
    """Publish cards and refs only for records actually admitted to the model's budget.

    A conversation already collected this turn keeps its citation number instead of gaining a
    duplicate card.
    """
    collected = configurable.get('conversations_collected', [])
    blocks = []
    used = 0
    elapsed_legend_emitted = False
    untrusted_legend_emitted = False
    with _collected_conversations_lock:
        numbers = {card.get('id'): number for number, card in enumerate(collected, start=1)}
        for conversation in conversations:
            number = numbers.get(conversation.id)
            block = conversations_to_string(
                [conversation], include_refs=True, index_start=number or len(collected) + 1, **render_options
            )
            if ELAPSED_LEGEND in block:
                if elapsed_legend_emitted:
                    block = block.replace(ELAPSED_LEGEND + '\n', '', 1)
                else:
                    elapsed_legend_emitted = True
            if UNTRUSTED_LEGEND in block:
                if untrusted_legend_emitted:
                    block = block.replace(UNTRUSTED_LEGEND + '\n', '', 1)
                else:
                    untrusted_legend_emitted = True
            size = len(block) + (len('\n\n---------------------\n\n') if blocks else 0)
            if used + size > MAX_RESULT_CHARS:
                if not blocks:
                    blocks.append(
                        'Error: Conversation exceeds the chat read budget; request fewer transcript segments '
                        'or omit the transcript.'
                    )
                else:
                    blocks.append(
                        truncation_note(
                            shown=len(blocks),
                            total=len(conversations),
                            unit='conversations',
                            how_to_get_more='Narrow the read for more detail.',
                        )
                    )
                break
            blocks.append(block)
            used += size
            if number is None:
                collected.append(conversation_to_citation_card(conversation))
                numbers[conversation.id] = len(collected)
            register_record_ref(configurable, 'conversations', conversation.id)
            if admitted_ids is not None:
                admitted_ids.add(conversation.id)
            for person in render_options.get('people') or ():
                if person.id in conversation.get_person_ids():
                    register_record_ref(configurable, 'people', person.id)
    return '\n\n---------------------\n\n'.join(blocks)


@tool
def get_conversations_tool(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    include_discarded: bool = False,
    statuses: Optional[str] = "processing,completed",
    max_transcript_segments: Optional[int] = None,
    include_transcript: bool = True,
    include_timestamps: bool = False,
    config: RunnableConfig = None,  # type: ignore[reportAssignmentType]  # langchain injects at runtime; None default for direct calls
) -> str:
    """
    Retrieve user conversations with complete details including transcripts, summaries, and metadata.

    Use this tool when:
    - User asks about recent conversations or specific time periods
    - You need conversation transcripts to answer questions
    - User wants to review what they discussed

    **IMPORTANT for summarization queries:**
    When user asks for weekly, monthly, or yearly summaries/overviews:
    - If get_daily_recaps_tool is available, call it first; use this tool only for detail or days without a recap
    - Set a high limit (e.g. 200) and max_transcript_segments=0 to retrieve summaries without transcripts
    - For very wide ranges the result is automatically capped to the most recent conversations so it cannot
      overflow context; summarize what is returned and offer to narrow the range if the user needs more detail
    Examples: "summarize my week", "what did I do this month", "recap my year"

    Transcript retrieval guidance:
    - An unfiltered read of the attached conversation includes its transcript. Lists default to summaries.
    - Only increase max_transcript_segments when user explicitly needs transcript content
    - Use reasonable limits (10-50 segments) for most queries - this usually covers key parts

    Args:
        start_date: Filter conversations after this date (ISO format in user's timezone: YYYY-MM-DDTHH:MM:SS+HH:MM, e.g. "2024-01-19T15:00:00-08:00")
        end_date: Filter conversations before this date (ISO format in user's timezone: YYYY-MM-DDTHH:MM:SS+HH:MM, e.g. "2024-01-19T23:59:59-08:00")
        limit: Number of conversations to retrieve (default: 20, max: 5000)
        offset: Pagination offset for retrieving additional conversations beyond the limit (default: 0)
        include_discarded: Include discarded conversations (default: False)
        statuses: Filter by processing status (default: "processing,completed")
        max_transcript_segments: Limit segments per conversation (0=none, suggest 10-50, max: 1000, -1=full transcript)
        include_transcript: Include full transcript (default: True)
        include_timestamps: Add timestamps to transcript segments (default: False)
    Returns:
        Formatted string with conversations including transcripts, summaries, action items, events, and attendees.
    """
    logger.info(f"🔧 get_conversations_tool called with params:")
    logger.info(f"   start_date: {start_date}")
    logger.info(f"   end_date: {end_date}")
    logger.info(f"   limit: {limit}")
    logger.info(f"   offset: {offset}")
    logger.info(f"   include_discarded: {include_discarded}")
    logger.info(f"   statuses: {statuses}")
    logger.info(f"   max_transcript_segments: {max_transcript_segments}")
    logger.info(f"   include_transcript: {include_transcript}")
    logger.info(f"   include_timestamps: {include_timestamps}")
    # print(f"   config: {config}")

    # Get config from parameter or context variable (like other tools do)
    cfg: Optional[Dict[str, Any]] = cast(Optional[Dict[str, Any]], config)
    if cfg is None:
        cfg = _agent_config()
        if cfg:
            logger.info(f"🔧 get_conversations_tool - got config from context variable")

    if cfg is None:
        logger.info(f"❌ get_conversations_tool - config is None")
        return "Error: Configuration not available"

    try:
        configurable: Any = cfg.get('configurable')
        uid = configurable.get('user_id')
    except (KeyError, TypeError, AttributeError) as e:
        logger.error("❌ get_conversations_tool - error accessing config: %s", type(e).__name__)
        return "Error: Configuration not available"

    if not uid:
        logger.info(f"❌ get_conversations_tool - no user_id in config")
        return "Error: User ID not found in configuration"
    logger.info(f"✅ get_conversations_tool - uid: {uid}")
    display_clock = clock_for_turn(configurable, str(uid))

    scope = chat_scope_from_config(configurable)
    start_date, end_date, scope_err = apply_chat_scope_dates(scope, start_date, end_date)
    if scope_err:
        return f"Error: {scope_err}"

    # Default to the attachment only for unfiltered reads. Preserve an explicit zero for summary-only requests.
    scoped_id = (scope or {}).get('conversation_id')
    if not scoped_id and not (start_date or end_date):
        scoped_id = (configurable.get('chat_scope') or {}).get('conversation_id')
    if max_transcript_segments is None:
        max_transcript_segments = -1 if scoped_id and include_transcript else 0
    if max_transcript_segments != -1:
        max_transcript_segments = min(max_transcript_segments, 1000)

    # Parse dates if provided (always in UTC)
    start_dt = None
    end_dt = None

    if start_date:
        try:
            # Parse ISO format with timezone - should be in user's timezone (YYYY-MM-DDTHH:MM:SS+HH:MM)
            start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
            if start_dt.tzinfo is None:
                return f"Error: start_date must include timezone in user's timezone format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-19T15:00:00-08:00'): {start_date}"
            logger.info("Parsed conversation start_date")
        except ValueError:
            return (
                f"Error: Invalid start_date format. Expected YYYY-MM-DDTHH:MM:SS+HH:MM in user's timezone: {start_date}"
            )

    if end_date:
        try:
            # Parse ISO format with timezone - should be in user's timezone (YYYY-MM-DDTHH:MM:SS+HH:MM)
            end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            if end_dt.tzinfo is None:
                return f"Error: end_date must include timezone in user's timezone format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-19T23:59:59-08:00'): {end_date}"
            logger.info("Parsed conversation end_date")
        except ValueError:
            return f"Error: Invalid end_date format. Expected YYYY-MM-DDTHH:MM:SS+HH:MM in user's timezone: {end_date}"

    limit = min(limit, 5000)

    # Parse statuses if provided
    status_list: List[str] = []
    if statuses:
        status_list = [s.strip() for s in statuses.split(',') if s.strip()]

    locked_count = 0
    try:
        if scoped_id:
            conversations_data, scoped_err = _scoped_conversation_fetch(
                uid,
                str(scoped_id),
                start_dt=start_dt,
                end_dt=end_dt,
                include_discarded=include_discarded,
                statuses=status_list or None,
            )
            if scoped_err:
                logger.info(f"⚠️ get_conversations_tool - {scoped_err}")
                return scoped_err
            if offset > 0:
                conversations_data = []
            else:
                conversations_data = conversations_data[:limit]
        else:
            # Get conversations
            conversations_data = conversations_db.get_conversations(
                uid,
                limit=limit,
                offset=offset,
                start_date=start_dt,
                end_date=end_dt,
                include_discarded=include_discarded,
                statuses=status_list,
            )

        # Count withholding metadata, then discard rows before deserialization or rendering.
        if conversations_data:
            conversations_data = history_gate.apply(uid, conversations_data)
            locked_count = sum(1 for conversation in conversations_data if conversation.get('is_locked', False))
            conversations_data = [c for c in conversations_data if not c.get('is_locked', False)]
    except Exception as e:
        logger.error("❌ Unexpected error retrieving conversations: %s", type(e).__name__, exc_info=True)
        return "An unexpected error occurred while fetching conversations. Please try again later."

    # Bound how many conversations are formatted for the chat model so a wide date range cannot
    # flood its context and freeze it (#4927). Newest-first, so this keeps the most recent.
    conversations_data, total_found, results_truncated = _cap_conversations_for_llm(conversations_data or [])

    logger.info(
        f"📊 get_conversations_tool - found {total_found} conversations"
        + (f" (showing most recent {len(conversations_data)})" if results_truncated else "")
    )

    if not conversations_data:
        msg = none_found('conversations', _date_scope(start_dt, end_dt, display_clock))
        withheld = _withheld_conversation_notes(locked=locked_count)
        if withheld:
            msg += '\n' + withheld
        logger.info(f"⚠️ get_conversations_tool - {msg}")
        return msg

    try:
        # Only load people if transcripts will be included (people are used for speaker names in transcripts)
        people: List[Person] = []
        user_name = (get_user_name(str(uid), use_default=False) or 'User') if include_transcript else None
        if include_transcript:
            # Get all person IDs from all conversations
            all_person_ids: Set[str] = set()
            for conv_data in conversations_data:
                segments = conv_data.get('transcript_segments', [])
                all_person_ids.update([s.get('person_id') for s in segments if s.get('person_id')])

            logger.info(f"🔍 get_conversations_tool - Found {len(all_person_ids)} unique person IDs")

            # Fetch people data
            if all_person_ids:
                people_data = users_db.get_people_by_ids(uid, list(all_person_ids))
                people = [Person(**p) for p in people_data]
                logger.info(f"🔍 get_conversations_tool - Loaded {len(people)} people")
        else:
            logger.warning(f"🔍 get_conversations_tool - Skipping people loading (transcript not included)")

        # Convert to Conversation objects
        conversations: List[Any] = []
        truncation_notes: Dict[str, str] = {}
        for conv_data in conversations_data:
            try:
                conversation = deserialize_conversation(conv_data)

                # Limit transcript segments if needed (mimicking integration.py pattern)
                if include_transcript:
                    safe_segments, _ = owner_safe_transcript_segments(conversation.transcript_segments or [])
                    conversation.transcript_segments = safe_segments
                if (
                    max_transcript_segments != -1
                    and conversation.transcript_segments
                    and len(conversation.transcript_segments) > max_transcript_segments
                ):
                    total_segments = len(conversation.transcript_segments)
                    conversation.transcript_segments = conversation.transcript_segments[:max_transcript_segments]
                    note = truncation_note(
                        shown=len(conversation.transcript_segments),
                        total=total_segments,
                        unit='transcript segments',
                        how_to_get_more='Increase max_transcript_segments or set it to -1 for the full transcript.',
                    )
                    if note:
                        truncation_notes[conversation.id] = note

                conversations.append(conversation)
            except Exception as e:
                logger.error("Error parsing conversation %s: %s", conv_data.get('id'), type(e).__name__)
                continue

        logger.info(f"🔍 get_conversations_tool - Converted {len(conversations)} conversation objects")

        # Return formatted string (timestamps rendered in the user's timezone for correct chat answers)
        result = _render_addressable_conversations(
            conversations,
            configurable=configurable,
            use_transcript=include_transcript,
            include_timestamps=include_timestamps,
            people=people,
            user_name=user_name,
            clock=display_clock,
            truncation_notes=truncation_notes,
        )
        withheld = _withheld_conversation_notes(locked=locked_count)
        if withheld:
            result = withheld + '\n\n' + result
        result = _bounded_result(result, total_found, results_truncated, already_bounded=True)
        logger.info(f"🔍 get_conversations_tool - Generated result string, length: {len(result)}")
        return result

    except Exception as e:
        logger.error("❌ Unexpected error in get_conversations_tool: %s", type(e).__name__, exc_info=True)
        return "An unexpected error occurred while fetching conversations. Please try again later."


@tool
def search_conversations_tool(
    query: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 5,
    max_transcript_segments: int = 0,
    include_transcript: bool = True,
    include_timestamps: bool = False,
    transcript_query: Optional[str] = None,
    transcript_cursor: Optional[str] = None,
    config: RunnableConfig = None,  # type: ignore[reportAssignmentType]  # langchain injects at runtime; None default for direct calls
) -> str:
    """
    Search conversations by topic/event or exact canonical conversation ID/share URL.

    Natural-language queries search titles/summaries and indexed transcript chunks - USE THIS FOR EVENTS/INCIDENTS.
    Canonical UUIDs and h.omi.me conversation links resolve to one exact conversation.

    When asked to search transcripts or verify an exact spoken detail, set transcript_query to a few literal
    words (e.g. "invoice", not "what was the invoice amount?"). This reads actual saved transcripts directly,
    including unindexed old and new recordings, without relying on semantic search. Continue with the returned
    transcript_cursor and unchanged query/dates until you find evidence or reach the end. A page with no match
    is not a complete search. Never guess a detail after pushback; cite the returned verbatim source.

    This tool matches words in conversation titles and summaries, with common synonyms, and ranks by how
    much of the query matches. It may not match meaning. Put the distinctive words in query (names,
    places, products, the thing itself), in the language the user speaks in recordings, and leave out
    words like "what did I say about". Good for finding when specific events happened or conversations
    with a specific person (e.g. "Steph").

    **CRITICAL: Use this tool for EVENT/INCIDENT questions:**
    - "When did a dog bite me?" → USE THIS TOOL
    - "What happened at the party?" → USE THIS TOOL
    - "When did I get injured?" → USE THIS TOOL
    - "When did I meet John?" → USE THIS TOOL
    - "What did I say about the accident?" → USE THIS TOOL
    - Any "when did X happen?" or "what happened when Y?" questions → USE THIS TOOL

    **When to use this tool:**
    - Questions about SPECIFIC EVENTS or INCIDENTS that happened to the user
    - Searching for topics (e.g., "knee injury", "salary raise")
    - Broad subject searches (e.g., "what have I talked about regarding relationships?")
    - Understanding overall themes or patterns in conversations

    **When NOT to use this tool:**
    - Not for recency/latest questions; use get_conversations_tool for those.
    - For user preferences/facts (use get_memories_tool for "what's my favorite X?", "do I like Y?")

    **Tip:** On an empty or off-topic result, call again with other words for the same thing before
    telling the user nothing was found.
    A no-match result may reflect an unavailable or incomplete transcript index. Never infer
    that a precise detail was absent from all recordings, and never guess an answer without
    transcript or other cited evidence, even if the user asks you to check again.

    Transcript retrieval guidance (same as other conversation tools):
    - By default (max_transcript_segments=0), no transcript segments are included
    - Only increase when user explicitly needs transcript content
    - Use 20-50 segments for most queries
    - Avoid -1 (full transcript) unless absolutely critical
    - Maximum allowed is 1000 segments to prevent context overflow

    Args:
        query: Natural language description of the concept/topic to search for (required)
        start_date: Filter conversations after this date (ISO format in user's timezone: YYYY-MM-DDTHH:MM:SS+HH:MM)
        end_date: Filter conversations before this date (ISO format in user's timezone: YYYY-MM-DDTHH:MM:SS+HH:MM)
        limit: Number of conversations to retrieve (default: 5, max: 20)
        max_transcript_segments: Limit transcript segments (default: 0=none, suggest 20-50 for normal use, max: 1000)
        include_transcript: Include full transcript (default: True)
        include_timestamps: Add timestamps to transcript segments (default: False)
        transcript_query: Literal words/phrase to search in saved transcripts directly, at most 200 characters.
        transcript_cursor: Opaque continuation from direct transcript search; omit for a new query/date scope.
    Returns:
        Formatted string with matching conversations, including transcripts, summaries, action items, events, and
        metadata.
    """
    logger.info("🔧 search_conversations_tool query_len=%s", len(query or ''))

    # Get config from parameter or context variable (like other tools do)
    cfg: Optional[Dict[str, Any]] = cast(Optional[Dict[str, Any]], config)
    if cfg is None:
        cfg = _agent_config()
        if cfg:
            logger.info(f"🔧 search_conversations_tool - got config from context variable")

    if cfg is None:
        logger.info(f"❌ search_conversations_tool - config is None")
        return "Error: Configuration not available"

    try:
        configurable: Any = cfg.get('configurable')
        uid = configurable.get('user_id')
    except (KeyError, TypeError, AttributeError) as e:
        logger.error("❌ search_conversations_tool - error accessing config: %s", type(e).__name__)
        return "Error: Configuration not available"

    if not uid:
        logger.info(f"❌ search_conversations_tool - no user_id in config")
        return "Error: User ID not found in configuration"
    display_clock = clock_for_turn(configurable, str(uid))
    logger.info(
        "✅ search_conversations_tool - uid=%s limit=%s",
        uid,
        limit,
    )
    exact_conversation_id = _parse_exact_search_reference(query)

    scope = chat_scope_from_config(configurable)
    # Compare the original arguments before scope intersection and clamping.
    guard = configurable.get('safety_guard')
    pages = guard.completed_transcript_pages if isinstance(guard, AgentSafetyGuard) else None
    page_key = None
    if transcript_query is not None and pages is not None:
        page_key = query_scope(
            dict(
                uid=uid,
                scope=scope,
                query=query,
                transcript_query=transcript_query,
                cursor=transcript_cursor,
                start=start_date,
                end=end_date,
                limit=limit,
                segments=max_transcript_segments,
                transcript=include_transcript,
                timestamps=include_timestamps,
            )
        )
    start_date, end_date, scope_err = apply_chat_scope_dates(scope, start_date, end_date)
    if scope_err:
        return f"Error: {scope_err}"

    # Cap max_transcript_segments at 1000 to prevent flooding LLM context
    if max_transcript_segments != -1:
        max_transcript_segments = min(max_transcript_segments, 1000)
        logger.info(f"📊 max_transcript_segments capped at: {max_transcript_segments}")

    # Parse dates to timestamps if provided
    starts_at = None
    ends_at = None
    start_dt = None
    end_dt = None

    if start_date:
        try:
            dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                return f"Error: start_date must include timezone in user's timezone format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-19T15:00:00-08:00'): {start_date}"
            logger.info("Parsed conversation search start_date")
            start_dt = dt
            starts_at = int(dt.timestamp())
        except ValueError:
            return (
                f"Error: Invalid start_date format. Expected YYYY-MM-DDTHH:MM:SS+HH:MM in user's timezone: {start_date}"
            )

    if end_date:
        try:
            dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                return f"Error: end_date must include timezone in user's timezone format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-19T23:59:59-08:00'): {end_date}"
            logger.info("Parsed conversation search end_date")
            end_dt = dt
            ends_at = int(dt.timestamp())
        except ValueError:
            return f"Error: Invalid end_date format. Expected YYYY-MM-DDTHH:MM:SS+HH:MM in user's timezone: {end_date}"

    # Limit to reasonable max
    limit = min(limit, 20)

    scoped_id = (scope or {}).get("conversation_id") if scope else None
    if scoped_id and exact_conversation_id and exact_conversation_id != str(scoped_id):
        return f"Error: Chat is scoped to conversation {scoped_id}; " f"cannot load a different conversation reference."

    if transcript_cursor is not None and transcript_query is None:
        return 'Error: transcript_cursor requires the original transcript_query.'
    if transcript_query is not None:
        if not include_transcript:
            return 'Error: direct transcript search requires include_transcript=true.'
        recall_evidence = begin_transcript_recall(configurable)

        def cite_transcript(conversation):
            with _collected_conversations_lock:
                collected = configurable.setdefault('conversations_collected', [])
                for index, card in enumerate(collected, start=1):
                    if card.get('id') == conversation.id:
                        number = index
                        break
                else:
                    collected.append(conversation_to_citation_card(conversation))
                    number = len(collected)
                register_record_ref(configurable, 'conversations', conversation.id)
                recall_evidence.found = True
            return f'[{number}]'

        return search_saved_transcripts_text(
            str(uid),
            transcript_query,
            start_date=start_dt,
            end_date=end_dt,
            limit=limit,
            cursor=transcript_cursor,
            conversation_id=str(scoped_id or exact_conversation_id) if (scoped_id or exact_conversation_id) else None,
            clock=display_clock,
            citation_for=cite_transcript,
            completed_pages=pages,
            page_key=page_key,
        )

    conversations_data: List[Dict[str, Any]] = []
    withheld_locked = 0
    withheld_discarded = 0
    transcript_search = ChatTranscriptSearch([], False)
    keyword_degraded = False
    vector_skipped = False
    active_path = 'firestore'
    history = history_gate.HistoryGate(str(uid))
    history_note = ''

    def with_keyword_note(result: str) -> str:
        if history_note:
            result += '\n\n' + history_note
        if keyword_degraded:
            result += '\n\n[Keyword index temporarily unavailable; results are semantic-only]'
        if vector_skipped:
            result += '\n\n[Summary-vector search did not run; results may be incomplete]'
        return result

    def record_path(path: str, count: int, degraded: bool = False) -> None:
        OMI_CHAT_SEARCH_TOOL_OUTCOMES_TOTAL.labels(
            path=path, outcome='degraded' if degraded else ('ok' if count else 'empty')
        ).inc()

    try:
        keyword_ids: List[str] = []
        vector_ids: List[str] = []
        if scoped_id:
            conversations_data, scoped_err = _scoped_conversation_fetch(
                uid,
                str(scoped_id),
                start_dt=start_dt,
                end_dt=end_dt,
                include_discarded=False,
                statuses=None,
            )
            if scoped_err:
                logger.info(f"⚠️ search_conversations_tool - {scoped_err}")
                return scoped_err
            conversation_ids = [str(scoped_id)]
        elif exact_conversation_id:
            conversation_ids = [exact_conversation_id]
            conversations_data = conversations_db.get_conversations_by_id(uid, conversation_ids, include_discarded=True)
            conversations_data = history.rows(conversations_data)
            conversations_data = [
                c for c in conversations_data if conversation_matches_date_range(c, starts_at, ends_at)
            ]
            withheld_locked = sum(
                1 for row in conversations_data if row.get('is_locked', False) and not row.get('discarded', False)
            )
            withheld_discarded = sum(1 for row in conversations_data if row.get('discarded', False))
            conversations_data = [
                c for c in conversations_data if not c.get('is_locked', False) and not c.get('discarded', False)
            ]
            if not conversations_data:
                record_path('firestore', 0)
                message = none_found(
                    'conversations', f"matching query {query!r} in {_date_scope(start_dt, end_dt, display_clock)}"
                )
                withheld = _withheld_conversation_notes(withheld_locked, withheld_discarded)
                return f"{message}\n{withheld}" if withheld else message
        else:
            # Search title/overview, summary vectors, and indexed transcript chunks. Share
            # one embedding across both vector namespaces when the index is available.
            active_path = 'keyword'
            history_note = history_gate.search_note(history.cutoff())
            if history_note:
                starts_at = history.floor_timestamp(starts_at)
                ends_at = ends_at or int(datetime.now(timezone.utc).timestamp()) + 86400
            try:
                keyword_ids = keyword_search_conversation_ids(
                    uid=uid, query=query, limit=limit, start_date=starts_at, end_date=ends_at, raise_on_error=True
                )
            except Exception:  # Keyword errors must not discard semantic results.
                keyword_degraded = True
                record_fallback(
                    component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded', log=logger
                )
            if query.strip():
                record_path('keyword', len(keyword_ids), keyword_degraded)
            active_path = 'vector'
            index_available = getattr(vector_db, 'index', None) is not None and pinecone_enabled()
            vector_skipped = not index_available
            # Vector and transcript failures must not discard keyword hits already in hand.
            try:
                query_vector = vector_db.embeddings.embed_query(query) if index_available else None
                vector_ids = vector_db.query_vectors(
                    query=query,
                    uid=uid,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    k=limit,
                    **({'query_vector': query_vector} if query_vector is not None else {}),
                )
                record_path('vector', len(vector_ids), not index_available)
                active_path = 'transcript'
                transcript_search = search_chat_transcript_chunks(
                    uid,
                    query,
                    limit=limit,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    query_vector=query_vector,
                    index_available=index_available,
                    search_transcript_chunks=vector_db.search_transcript_chunks,
                )
                record_path('transcript', len(transcript_search.conversation_ids), not transcript_search.searched)
            except Exception as e:
                if not keyword_ids and not vector_ids:
                    raise
                vector_skipped = vector_skipped or active_path == 'vector'
                record_path(active_path, 0, degraded=True)
                logger.warning("search_conversations_tool %s search failed (%s)", active_path, type(e).__name__)
            conversation_ids = merge_chat_conversation_ids(
                keyword_ids, transcript_search.conversation_ids, vector_ids, limit
            )

        if scoped_id or exact_conversation_id:
            record_path('firestore', len(conversations_data))
        logger.info(
            "📊 search_conversations_tool - found %s results (%s keyword, %s vector) query_mode=%s",
            len(conversation_ids),
            len(keyword_ids),
            len(vector_ids),
            'exact-reference' if exact_conversation_id else 'semantic',
        )

        if not conversation_ids and keyword_degraded:
            # Part of the search failed, so this is not an empty result.
            return with_keyword_note(lookup_failed('conversations'))
        if not conversation_ids:
            date_range = f" {_date_scope(start_dt, end_dt, display_clock)}" if start_dt or end_dt else ''
            msg = (
                none_found('conversations', f"matching query {query!r}{date_range}")
                + ' '
                + chat_transcript_coverage_note(transcript_search.searched)
            )
            logger.info(
                "⚠️ search_conversations_tool - no results query_mode=%s",
                'exact-reference' if exact_conversation_id else 'semantic',
            )
            return with_keyword_note(msg)

        if not scoped_id and not exact_conversation_id:
            active_path = 'firestore'
            conversations_data = conversations_db.get_conversations_by_id(uid, conversation_ids, include_discarded=True)
            record_path('firestore', len(conversations_data))
            if not conversations_data:
                date_scope = f" in {_date_scope(start_dt, end_dt, display_clock)}" if start_dt or end_dt else ''
                msg = none_found('conversations', f"matching query {query!r}{date_scope}")
                return with_keyword_note(msg + ' ' + chat_transcript_coverage_note(transcript_search.searched))
            # Index hits can be stale vs created_at; re-check the hydrated document against the
            # hard chat window before counting rows as withheld or rendering evidence.
            start_bound = start_dt.timestamp() if start_dt is not None else None
            end_bound = end_dt.timestamp() if end_dt is not None else None
            conversations_data = history.rows(
                c for c in conversations_data if conversation_matches_date_range(c, start_bound, end_bound)
            )
            withheld_locked += sum(
                1 for row in conversations_data if row.get('is_locked', False) and not row.get('discarded', False)
            )
            withheld_discarded += sum(1 for row in conversations_data if row.get('discarded', False))
            conversations_data = [
                c for c in conversations_data if not c.get('is_locked', False) and not c.get('discarded', False)
            ]
            if not conversations_data:
                date_scope = f" in {_date_scope(start_dt, end_dt, display_clock)}" if start_dt or end_dt else ''
                msg = none_found('conversations', f"matching query {query!r}{date_scope}")
                withheld = _withheld_conversation_notes(withheld_locked, withheld_discarded)
                return with_keyword_note(
                    msg
                    + (f"\n{withheld}" if withheld else '')
                    + ' '
                    + chat_transcript_coverage_note(transcript_search.searched)
                )

        logger.info(f"🔍 search_conversations_tool - Loaded {len(conversations_data)} full conversations")

        # Only load people if transcripts will be included
        people: List[Person] = []
        user_name = (get_user_name(str(uid), use_default=False) or 'User') if include_transcript else None
        if include_transcript:
            # Get all person IDs
            all_person_ids: Set[str] = set()
            for conv_data in conversations_data:
                segments = conv_data.get('transcript_segments', [])
                all_person_ids.update([s.get('person_id') for s in segments if s.get('person_id')])

            logger.info(f"🔍 search_conversations_tool - Found {len(all_person_ids)} unique person IDs")

            # Fetch people data
            if all_person_ids:
                people_data = users_db.get_people_by_ids(uid, list(all_person_ids))
                people = [Person(**p) for p in people_data]
                logger.info(f"🔍 search_conversations_tool - Loaded {len(people)} people")
        else:
            logger.warning(f"🔍 search_conversations_tool - Skipping people loading (transcript not included)")

        # Convert to Conversation objects
        conversations: List[Any] = []
        truncation_notes: Dict[str, str] = {}
        for conv_data in conversations_data:
            try:
                conversation = deserialize_conversation(conv_data)

                # Limit transcript segments if needed
                if include_transcript:
                    safe_segments, _ = owner_safe_transcript_segments(conversation.transcript_segments or [])
                    conversation.transcript_segments = safe_segments
                if (
                    max_transcript_segments != -1
                    and conversation.transcript_segments
                    and len(conversation.transcript_segments) > max_transcript_segments
                ):
                    total_segments = len(conversation.transcript_segments)
                    conversation.transcript_segments = conversation.transcript_segments[:max_transcript_segments]
                    note = truncation_note(
                        shown=len(conversation.transcript_segments),
                        total=total_segments,
                        unit='transcript segments',
                        how_to_get_more='Increase max_transcript_segments or set it to -1 for the full transcript.',
                    )
                    if note:
                        truncation_notes[conversation.id] = note

                conversations.append(conversation)
            except Exception as e:
                logger.error("Error parsing conversation search result: %s", type(e).__name__)
                continue

        logger.info(f"🔍 search_conversations_tool - Converted {len(conversations)} conversation objects")

        # Return formatted string
        if scoped_id:
            result_header = f"Found {len(conversations)} conversations in the active chat scope '{query}':"
        elif exact_conversation_id:
            result_header = f"Found {len(conversations)} conversations matching exactly '{query}':"
        elif vector_skipped and lexical_recall_enabled():
            result_header = keyword_result_header(
                query, len(conversations), conversation_missing_words(query, conversations_data)
            )
        else:
            result_header = (
                f"{len(conversations)} nearest conversations for '{query}' "
                "(semantic search returns the closest matches even when none is relevant; check before citing)"
            )
        result = result_header + '\n\n'
        withheld = _withheld_conversation_notes(withheld_locked, withheld_discarded)
        if withheld:
            result = withheld + '\n\n' + result
        admitted_ids: Set[str] = set()
        result += _render_addressable_conversations(
            conversations,
            configurable=configurable,
            admitted_ids=admitted_ids,
            use_transcript=include_transcript,
            include_timestamps=include_timestamps,
            people=people,
            user_name=user_name,
            clock=display_clock,
            truncation_notes=truncation_notes,
        )
        excerpt_rows, owner_notes = (
            _owner_safe_conversation_rows([row for row in conversations_data if row.get('id') in admitted_ids])
            if include_transcript
            else ([], {})
        )
        transcript_excerpts = (
            chat_transcript_excerpts(
                excerpt_rows,
                transcript_search,
                clock=display_clock,
            )
            if include_transcript
            else {}
        )
        shown_excerpts = 0
        for cid, excerpt in transcript_excerpts.items():
            block = (
                f"\n\nVerbatim transcript excerpt from conversation {cid}:\n"
                + (owner_notes.get(cid, '') + '\n' if owner_notes.get(cid) else '')
                + untrusted_block('transcript', excerpt)
            )
            if len(result) + len(block) > MAX_RESULT_CHARS:
                note = truncation_note(
                    shown=shown_excerpts,
                    total=None,
                    unit='transcript excerpts',
                    how_to_get_more='Request fewer conversations or a narrower query.',
                    cut=True,
                )
                result += '\n\n' + note
                break
            result += block
            shown_excerpts += 1
        if transcript_excerpts and UNTRUSTED_LEGEND not in result:
            result = f"{UNTRUSTED_LEGEND}\n{result}"
        if not exact_conversation_id and not scoped_id:
            coverage_note = chat_transcript_coverage_note(transcript_search.searched)
            if coverage_note:
                result += '\n\n' + coverage_note

        logger.info(f"🔍 search_conversations_tool - Generated result string, length: {len(result)}")

        return with_keyword_note(result)

    except Exception as e:
        record_path(active_path, 0, degraded=True)
        logger.warning("search_conversations_tool %s lookup failed (%s)", active_path, type(e).__name__)
        return with_keyword_note(lookup_failed('conversations'))
