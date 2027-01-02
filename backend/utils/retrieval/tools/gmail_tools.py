"""
Tools for accessing Gmail messages.
"""

import base64
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, cast

from langchain_core.tools import tool  # type: ignore[reportUnknownVariableType]  # langchain @tool decorator partially typed
from langchain_core.runnables import RunnableConfig

from utils.executors import db_executor, run_blocking
from utils.retrieval.tools.integration_base import (
    ensure_capped,
    prepare_access,
    retry_on_auth_async,
)
from utils.model_text import (
    DisplayClock,
    UNTRUSTED_LEGEND,
    count_header,
    format_instant,
    sign_in_failed,
    truncation_note,
    untrusted_block,
)
from utils.user_clock import clock_for_config

# Import shared Google utilities
from utils.integrations_registry import scope_consent_pending
from utils.retrieval.turn_refs import register_record_ref
from utils.retrieval.tools.google_utils import (
    GMAIL_READONLY_SCOPE,
    GOOGLE_INTEGRATION_KEY,
    google_api_request,
    google_integration_has_scope,
    refresh_google_token,
)
import logging

logger = logging.getLogger(__name__)

SIGN_IN_EXPIRED = "Google authentication expired. Please reconnect your Google account from settings."


async def get_gmail_messages(
    access_token: str,
    query: Optional[str] = None,
    max_results: int = 10,
    label_ids: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Fetch messages from Gmail API.

    Args:
        access_token: Google access token (from google_calendar integration)
        query: Optional Gmail search query (e.g., "from:example@gmail.com", "subject:meeting")
        max_results: Maximum number of messages to return
        label_ids: Optional list of label IDs to filter by (e.g., ['INBOX', 'UNREAD'])

    Returns:
        List of message metadata
    """
    params: Dict[str, Any] = {
        'maxResults': min(max_results, 50),  # Gmail API limit is 50
    }

    if query:
        params['q'] = query

    # Gmail API expects labelIds as a comma-separated string
    if label_ids:
        params['labelIds'] = label_ids

    message_ids: List[Any] = []
    page_token = None

    while True:
        page_params = dict(params)
        if page_token:
            page_params['pageToken'] = page_token

        data = await google_api_request(
            "GET",
            'https://www.googleapis.com/gmail/v1/users/me/messages',
            access_token,
            params=page_params,
        )

        ids = [msg['id'] for msg in data.get('messages', [])]
        message_ids.extend(ids)

        if len(message_ids) >= max_results:
            message_ids = message_ids[:max_results]
            break

        page_token = data.get('nextPageToken')
        if not page_token:
            break

    messages: List[Dict[str, Any]] = []
    for msg_id in message_ids:
        msg_data = await google_api_request(
            "GET",
            f'https://www.googleapis.com/gmail/v1/users/me/messages/{msg_id}',
            access_token,
            params={'format': 'full'},
        )
        messages.append(msg_data)

    return messages


def parse_gmail_message(message: Dict[str, Any], clock: Optional[DisplayClock] = None) -> Dict[str, Any]:
    """
    Parse a Gmail message object into a readable format.

    Args:
        message: Gmail API message object

    Returns:
        Parsed message dict with subject, from, to, date, snippet, body
    """
    candidate_message: Any = message
    if not isinstance(candidate_message, dict):
        candidate_message = {}
    message = candidate_message
    raw_payload = message.get('payload')
    payload = raw_payload if isinstance(raw_payload, dict) else {}
    raw_headers = payload.get('headers')
    headers = raw_headers if isinstance(raw_headers, list) else []

    # Extract headers defensively
    header_dict: Dict[str, str] = {}
    for h in headers:
        if isinstance(h, dict) and h.get('name') is not None and h.get('value') is not None:
            header_dict[str(h['name']).lower()] = str(h['value'])

    # Extract body defensively
    body_text = ''
    raw_parts = payload.get('parts')
    if isinstance(raw_parts, list):
        # Multipart message
        for part in raw_parts:
            if not isinstance(part, dict):
                continue
            mime = part.get('mimeType')
            raw_body = part.get('body')
            body_dict = raw_body if isinstance(raw_body, dict) else {}
            data = body_dict.get('data', '')
            if mime == 'text/plain' and data:
                body_text = base64.urlsafe_b64decode(data).decode('utf-8', errors='ignore')
                break
            elif mime == 'text/html' and data and not body_text:
                body_text = base64.urlsafe_b64decode(data).decode('utf-8', errors='ignore')
                break
    else:
        # Single part message
        if payload.get('mimeType') == 'text/plain':
            raw_body = payload.get('body')
            body_dict = raw_body if isinstance(raw_body, dict) else {}
            data = body_dict.get('data', '')
            if data:
                body_text = base64.urlsafe_b64decode(data).decode('utf-8', errors='ignore')
    date_str: str = header_dict.get('date', '')
    # Parse date
    date_parsed = None
    if date_str:
        try:
            date_parsed = parsedate_to_datetime(date_str)
        except Exception:
            pass

    return {
        'id': message.get('id'),
        'threadId': message.get('threadId'),
        'subject': header_dict.get('subject', '(No subject)'),
        'from': header_dict.get('from', 'Unknown'),
        'to': header_dict.get('to', 'Unknown'),
        'date': (
            format_instant(date_parsed, clock or DisplayClock.utc())
            if date_parsed
            else 'unknown time (email date could not be parsed)'
        ),
        'snippet': message.get('snippet', ''),
        'body': body_text,
    }


def _format_gmail_messages(
    messages: List[Dict[str, Any]],
    clock: DisplayClock,
    *,
    max_results: int,
    query: Optional[str],
    label: Optional[str],
) -> str:
    """Render Gmail search results with source text fenced and page caps explained."""
    del query, label  # The result scope is already represented by the search that produced this page.
    result = (
        count_header(
            "Gmail Messages",
            shown=len(messages),
            order="Gmail search order",
            more_may_exist=len(messages) >= max_results,
        )
        + "\n\n"
    )

    for i, message in enumerate(messages, 1):
        parsed = parse_gmail_message(message, clock)
        result += f"{i}. Subject: {untrusted_block('Gmail subject', str(parsed['subject']))}\n"
        result += f"   From: {untrusted_block('Gmail sender', str(parsed['from']))}\n"
        result += f"   To: {untrusted_block('Gmail recipient', str(parsed['to']))}\n"
        result += f"   Received: {parsed['date']}\n"
        snippet = str(parsed['snippet'] or '')
        if snippet:
            preview = snippet[:200]
            if len(snippet) > 200:
                preview += '...'
            result += f"   Preview: {untrusted_block('Gmail snippet', preview)}\n"
            if len(snippet) > 200:
                result += (
                    "   "
                    + truncation_note(
                        shown=200,
                        total=len(snippet),
                        unit="email preview characters",
                        how_to_get_more="Open or search for the full email body.",
                    )
                    + "\n"
                )
        result += "\n"

    if len(messages) >= max_results:
        result += "\n" + truncation_note(
            shown=len(messages),
            total=None,
            cut=True,
            unit="email messages",
            how_to_get_more="Narrow the Gmail query or ask for another label to inspect additional messages.",
        )
    if messages:
        result += "\n\n" + UNTRUSTED_LEGEND
    return result.strip()


@tool
async def get_gmail_messages_tool(
    query: Optional[str] = None,
    max_results: int = 10,
    label: Optional[str] = None,
    config: RunnableConfig = None,  # type: ignore[reportAssignmentType]  # langchain injects at runtime; None default for direct calls
) -> str:
    """
    Retrieve emails from the user's Gmail inbox.

    Use this tool when:
    - User asks "show me my emails" or "what emails do I have?"
    - User asks about emails from a specific person (e.g., "emails from John")
    - User asks about emails with a specific subject (e.g., "emails about meeting")
    - User asks "do I have any unread emails?" or "show me unread emails"
    - User mentions checking their email or inbox
    - **ALWAYS use this tool when the user asks about their Gmail or emails**

    Query examples:
    - "from:example@gmail.com" - emails from a specific sender
    - "subject:meeting" - emails with "meeting" in subject
    - "is:unread" - unread emails
    - "is:read" - read emails
    - "has:attachment" - emails with attachments
    - "after:2024/1/1" - emails after a date
    - "before:2024/1/31" - emails before a date
    - "from:john subject:meeting" - combination of filters

    Label examples:
    - "INBOX" - inbox emails
    - "SENT" - sent emails
    - "DRAFT" - draft emails
    - "UNREAD" - unread emails (will be converted to "is:unread" query)

    Args:
        query: Optional Gmail search query (e.g., "from:example@gmail.com", "subject:meeting", "is:unread")
        max_results: Maximum number of emails to return (default: 10, max: 50)
        label: Optional label to filter by (e.g., "INBOX", "SENT", "DRAFT"). "UNREAD" is handled as a query operator. Can be combined with query.

    Returns:
        Formatted list of emails with their details.
    """
    # No new grant can carry the Gmail scope while it is pending, so never ask the user to (re)connect.
    unavailable = (
        'Gmail access is not available in Omi yet.'
        if scope_consent_pending(GOOGLE_INTEGRATION_KEY, GMAIL_READONLY_SCOPE)
        else None
    )
    try:
        uid, integration, access_token, access_err = await run_blocking(
            db_executor,
            prepare_access,
            cast(Optional[Dict[str, Any]], config),
            'google_calendar',
            'Gmail',
            unavailable
            or 'Gmail is not connected. Please connect your Google account from settings to view your emails.',
            unavailable or 'Gmail access token not found. Please reconnect your Google account from settings.',
            'Error checking Gmail connection',
        )
        if access_err:
            return access_err
        if not uid or not integration or not access_token:
            return 'Error checking Gmail connection'
        clock = clock_for_config(config, uid)

        # A Google grant created before Gmail was requested carries no Gmail scope; calling
        # the Gmail API with it fails with an opaque 403. Only suggest consent when it is available.
        if not google_integration_has_scope(integration, GMAIL_READONLY_SCOPE):
            return unavailable or (
                'Gmail access has not been granted for this Google account. '
                'Please reconnect Gmail from settings and approve email access.'
            )

        # Safe max_results coercion and bounds
        try:
            max_results = int(max_results)
        except (ValueError, TypeError):
            max_results = 10
        if max_results < 1:
            max_results = 1

        max_results = ensure_capped(max_results, 50, "⚠️ get_gmail_messages_tool - max_results capped from {} to {}")

        # Build label_ids defensively if label is provided
        # Note: "UNREAD" is a search operator, not a label, so handle it in query
        label_ids = None
        if label is not None:
            candidate_label: Any = label
            if isinstance(candidate_label, str) and candidate_label.strip():
                label_upper = candidate_label.strip().upper()
                # If label is UNREAD, add it to query instead
                if label_upper == 'UNREAD':
                    candidate_query: Any = query
                    if candidate_query and isinstance(candidate_query, str) and candidate_query.strip():
                        query = f"{candidate_query.strip()} is:unread"
                    else:
                        query = "is:unread"
                else:
                    # Valid labels: INBOX, SENT, DRAFT, TRASH, SPAM, etc.
                    label_ids = [label_upper]

        # Fetch messages
        messages, err = await retry_on_auth_async(
            get_gmail_messages,
            {
                'access_token': access_token,
                'query': query,
                'max_results': max_results,
                'label_ids': label_ids,
            },
            refresh_google_token,
            uid,
            integration,
            unavailable or SIGN_IN_EXPIRED,
            (
                "Authentication failed",
                "401",
                "token may be expired",
                "Google API error 401",
            ),
        )
        if err:
            if err == SIGN_IN_EXPIRED and not unavailable:
                return sign_in_failed(err, must_reconnect=bool(integration.get('reauth_required')))
            return err

        if not messages:
            query_info = f" matching '{query}'" if query else ""
            label_info = f" in {label}" if label else ""
            return f"No emails found{query_info}{label_info}."

        for message in messages:
            register_record_ref((config or {}).get('configurable'), 'gmail_messages', message.get('id'))
        return _format_gmail_messages(messages, clock, max_results=max_results, query=query, label=label)
    except Exception as e:
        logger.error(f"❌ Unexpected error in get_gmail_messages_tool: {e}", exc_info=True)
        return "An unexpected error occurred while fetching Gmail messages. Please try again later."
