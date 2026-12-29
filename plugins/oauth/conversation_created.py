import asyncio
from datetime import datetime, timedelta, timezone
import re

import requests
import templates as templates
from db import *
from fastapi import HTTPException, Request, APIRouter
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from models import Conversation, EndpointResponse
from redis.exceptions import RedisError

try:
    from .client import get_notion, DEFAULT_TIMEOUT, _safe_json
    from .notion_crm_auth import delivery_uid as notion_crm_delivery_uid
    from .notion_setup_auth import (
        BROWSER_COOKIE, bind_browser, browser_secret, grant_of, launch_claims, remember_browser, seconds_left, spend_grant,
    )
except (ImportError, ValueError):
    from oauth.client import get_notion, DEFAULT_TIMEOUT, _safe_json
    from oauth.notion_crm_auth import delivery_uid as notion_crm_delivery_uid
    from oauth.notion_setup_auth import (
        BROWSER_COOKIE, bind_browser, browser_secret, grant_of, launch_claims, remember_browser, seconds_left, spend_grant,
    )

router = APIRouter()
# noinspection PyRedeclaration
templates = Jinja2Templates(directory="templates")

# https://developers.notion.com/reference/request-limits
TEXT_OBJECT_LIMIT = 2000
TEXT_OBJECTS_PER_PROPERTY = 100

# How a save ended. Omi's backend tries a 5xx again and drops any other failure.
SAVED = "saved"
TRY_AGAIN = "try_again"  # Notion is busy or unreachable
NEEDS_PERSON = "needs_person"  # the database is gone, no longer shared, or changed
REFUSED = "refused"  # our own request was wrong

DATABASE_FIELDS = {
    "Title": "title",
    "Speakers": "number",
    "Category": "select",
    "Duration (seconds)": "number",
    "Overview": "rich_text",
}


PRIVATE_PAGE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
UPDATE_APP = 'Please update the Omi app, then open Notion setup from Omi again.'
LINK_EXPIRED = 'This setup link expired. Open Notion setup from the Omi app again.'
NOT_CONNECTED = "Notion wasn't connected. You can try again."


def _setup_link_error(request: Request, message: str, *, status_code: int = 401):
    return templates.TemplateResponse(
        request=request,
        name="setup_notion_crm.html",
        context={"error_message": message},
        status_code=status_code,
        headers=PRIVATE_PAGE,
    )


def _setup_page(request: Request, uid: str, grant: dict, error_message: str | None = None):
    left = seconds_left(grant)
    if left <= 0:
        return _setup_link_error(request, LINK_EXPIRED)
    if not get_notion().oauth_client_secret:
        raise HTTPException(status_code=503, detail='Notion setup is unavailable')
    browser = browser_secret(request)
    if not bind_browser(grant, browser):
        return _setup_link_error(request, LINK_EXPIRED)
    response = templates.TemplateResponse(
        request=request,
        name="setup_notion_crm.html",
        context={"oauth_url": get_notion().get_oauth_url(uid, browser, grant, min(left, 600)), "error_message": error_message},
        headers=PRIVATE_PAGE,
    )
    remember_browser(response, browser)
    return response


@router.get('/setup-notion-crm', response_class=HTMLResponse, tags=['notion'])
async def setup_notion_crm(request: Request, uid: str = '', omi_token: str = ''):
    """
    Simple setup page Form page for Notion CRM plugin. Opens only from a link the backend signed.
    """
    claims = launch_claims(request, uid, omi_token, 'setup')
    if claims is None:
        # Phone builds before Sep 20 2026 append "?uid=" to a link that already has a query.
        unsigned = not omi_token or '?' in omi_token
        return _setup_link_error(request, UPDATE_APP if unsigned else LINK_EXPIRED)
    return _setup_page(request, claims['sub'], grant_of(claims))


@router.get('/auth/notion/callback', response_class=HTMLResponse, tags=['notion'])
async def callback_auth_notion_crm(request: Request, state: str = '', code: str = ''):
    """
    Callback from Notion Oauth.
    """

    # Consume the state atomically: it is single-use and tied to the browser that
    # opened setup, so a replayed or forwarded callback is rejected here, before
    # any token exchange.
    started = get_notion().consume_state_token(state, request.cookies.get(BROWSER_COOKIE, ''))
    if not started:
        return _setup_link_error(request, LINK_EXPIRED)
    uid, grant = started["uid"], started["grant"]
    if not code:  # The person declined, or Notion sent an error instead of a code.
        return _setup_page(request, uid, grant, NOT_CONNECTED)

    # Get access token
    oauth_ok = get_notion().get_access_token(code)
    if not isinstance(oauth_ok, dict) or "error" in oauth_ok:
        err = oauth_ok.get("error", {}) if isinstance(oauth_ok, dict) else {}
        print(f"Error: HTTP_{err.get('status')}")
        return _setup_page(request, uid, grant, "Something went wrong. Please try again! \n (code: 400001)")

    oauth = oauth_ok.get("result")
    if not oauth or not hasattr(oauth, "access_token"):
        return _setup_page(request, uid, grant, "Something went wrong. Please try again! \n (code: 400001)")

    # Validate access token
    access_token = oauth.access_token
    if oauth.access_token == "":
        return _setup_page(request, uid, grant, "Something went wrong. Please try again! \n (code: 400002)")

    # Get database to create creds_notion_crm
    databases_ok = get_notion().get_databases_edited_time_desc(access_token)
    if not isinstance(databases_ok, dict) or "error" in databases_ok:
        err = databases_ok.get("error", {}) if isinstance(databases_ok, dict) else {}
        print(f"Error: HTTP_{err.get('status')}")
        return _setup_page(request, uid, grant, "Something went wrong. Please try again! \n (code: 400003)")

    # Pick top
    databases = databases_ok.get("result", [])
    if not isinstance(databases, list) or len(databases) == 0 or getattr(databases[0], "id", "") == "":
        return _setup_page(request, uid, grant, "There is no database. Please try again!  \n (code: 400004)")
    database_id = databases[0].id

    # Validate the database
    try:
        ok = validate_database(database_id, access_token)
        if not ok:
            return _setup_page(request, uid, grant, "Something went wrong. Please try again! \n (code: 400005)")
    except HTTPException:
        return _setup_page(request, uid, grant, "Something went wrong. Please try again! \n (code: 400005)")

    if not spend_grant(grant):
        return _setup_link_error(request, LINK_EXPIRED)
    try:
        store_notion_crm_connection(uid, access_token, database_id)
    except RedisError:
        # The save attempt spent the link, so only a fresh launch can retry.
        return _setup_link_error(
            request, "Something went wrong. Open Notion setup from the Omi app again. (code: 400006)", status_code=200
        )
    clear_notion_refusals(uid)
    return templates.TemplateResponse(request=request, name="okpage.html", headers=PRIVATE_PAGE)


@router.get('/setup/notion-crm', tags=['notion'])
def is_setup_completed(request: Request, uid: str = '', omi_token: str = ''):
    """
    Check if the user has setup the Notion CRM plugin.

    Without the backend's proof the answer is always the same, so it says nothing about the
    account. It is "completed" because installed apps show a refusal or a "no" as a broken
    connection: phone builds before Oct 23 2026 ask without the proof when the page opens, and
    later ones ask with an expired one when it is resumed. Enabling the app is decided by the
    backend's own signed check, never by this answer: when that check is signed with a key this
    service lacks, the answer is 503, which the backend refuses.
    """
    if launch_claims(request, uid, omi_token, 'status') is None:
        return {'is_setup_completed': True}
    notion_api_key, notion_database_id, _ = _notion_connection(uid)
    return {'is_setup_completed': notion_api_key is not None and notion_database_id is not None}


@router.post('/notion-crm', tags=['notion'], response_model=EndpointResponse)
async def notion_crm(request: Request, conversation: Conversation, uid: str = ''):
    """
    The actual plugin that gets triggered when a conversation gets created, and adds the conversation to the Notion CRM.
    """
    account = await notion_crm_delivery_uid(request, uid)
    return await asyncio.to_thread(_save_for_account, account, request, conversation)


def _notion_connection(uid: str):
    try:
        return get_notion_crm_connection(uid)
    except RedisError:
        raise HTTPException(status_code=503, detail='Notion connection is unavailable') from None


def _save_for_account(uid: str, request: Request, conversation: Conversation) -> dict:
    notion_api_key, database_id, connection_id = _notion_connection(uid)
    if not notion_api_key:
        return {'message': 'Your Notion CRM plugin is not setup properly. Check your plugin settings.'}

    # Older payloads can lack the id; the delivery key names the conversation too.
    delivery_key = request.headers.get('X-Omi-Idempotency-Key')
    conversation_id = conversation.id or delivery_key or str(conversation.created_at)
    if notion_saves_stopped(uid, connection_id):
        print('notion_crm outcome: skipped, in total', record_notion_skip(uid, conversation_id))
        return {}

    outcome = save_delivery(
        uid,
        delivery_key,
        notion_api_key,
        database_id,
        conversation,
    )
    print('notion_crm outcome:', outcome)
    if outcome == TRY_AGAIN:
        raise HTTPException(status_code=503, detail='Notion is unavailable')
    if outcome == REFUSED:
        raise HTTPException(status_code=422, detail='Notion refused the request')
    if outcome == SAVED:
        clear_notion_refusals(uid)
    elif count_notion_refusal(uid, conversation_id, connection_id) == NOTION_REFUSALS_BEFORE_STOP:
        print('notion_crm outcome: stopped')
    # One person's lost database answers 200: any other status counts against the app for
    # everybody who uses it, and trying again cannot help.
    return {}


def save_delivery(uid: str, delivery_key: str | None, notion_api_key: str, database_id: str, conversation) -> str:
    """Save a conversation once, even when Omi delivers it again after an answer that got lost."""
    if delivery_key and is_notion_delivery_saved(uid, delivery_key):
        return SAVED
    started = notion_delivery_started(uid, delivery_key) if delivery_key else None
    if started:
        found = _find_page(uid, notion_api_key, database_id, conversation, started)
        if found is None:
            return TRY_AGAIN
        if found:
            mark_notion_delivery(uid, delivery_key, 'saved')
            return SAVED
    elif delivery_key:
        mark_notion_delivery(uid, delivery_key, 'started')
    outcome = create_notion_row(notion_api_key, database_id, conversation, uid=uid)
    if delivery_key and outcome == SAVED:
        mark_notion_delivery(uid, delivery_key, 'saved')
    elif delivery_key and outcome != TRY_AGAIN:
        forget_notion_delivery(uid, delivery_key)
    return outcome


def _page_values(properties: dict) -> list:
    """What a page shows, the same for properties we send and properties Notion returns."""

    def text(objects: list) -> str:
        return "".join(item["text"]["content"] for item in objects)

    return [
        text(properties["Title"]["title"]),
        text(properties["Overview"]["rich_text"]),
        properties["Category"]["select"]["name"],
        properties["Speakers"]["number"],
        properties["Duration (seconds)"]["number"],
    ]


def _find_page(uid: str, notion_api_key: str, database_id: str, conversation, started: datetime) -> bool | None:
    """Whether an earlier attempt that got no clear answer did save the page. None when Notion cannot say.

    A page counts only when every value in it is the one this conversation would write, whole summary
    included, and no other conversation has claimed the page. In doubt the answer is no: a second page
    is better than a lost conversation.
    """
    properties = _build_notion_conversation_properties(conversation)[0]
    properties["Overview"]["rich_text"] = properties["Overview"]["rich_text"][:TEXT_OBJECTS_PER_PROPERTY]
    title = properties["Title"]["title"][0]["text"]["content"]
    # Notion rounds created_time down to the minute.
    since = started - timedelta(minutes=2)
    try:
        resp = requests.post(
            f'https://api.notion.com/v1/databases/{database_id}/query',
            json={
                "page_size": 100,
                "filter": {
                    "and": [
                        {"timestamp": "created_time", "created_time": {"on_or_after": since.isoformat()}},
                        {"property": "Title", "title": {"starts_with": title}},
                        {
                            "property": "Duration (seconds)",
                            "number": {"equals": properties["Duration (seconds)"]["number"]},
                        },
                    ]
                },
            },
            headers=_notion_headers(notion_api_key),
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException:
        return None
    if resp.status_code != 200:
        # A refusal the save itself will meet again is left for the save to report.
        return None if _outcome(resp.status_code) == TRY_AGAIN else False
    for page in _safe_json(resp).get("results") or []:
        try:
            same = _page_values(page["properties"]) == _page_values(properties)
        except (KeyError, TypeError):
            continue
        if same and claim_notion_page(uid, page["id"]):
            return True
    return False


def _outcome(status_code: int) -> str:
    """https://developers.notion.com/reference/status-codes"""
    if 200 <= status_code < 300:
        return SAVED
    if status_code in (401, 403, 404):
        return NEEDS_PERSON
    if status_code in (409, 429) or status_code >= 500:
        return TRY_AGAIN
    return REFUSED


class DatabaseUnusable(HTTPException):
    def __init__(self, detail: str, outcome: str):
        super().__init__(status_code=400, detail=detail)
        self.outcome = outcome


def validate_database(database_id: str, notion_api_key: str):
    # Validate table exists and has correct fields
    database_ok = get_notion().get_database(database_id, notion_api_key)
    if not isinstance(database_ok, dict) or "error" in database_ok:
        err = database_ok.get("error", {}) if isinstance(database_ok, dict) else {}
        raise DatabaseUnusable(f"Something went wrong.\n{err}", _outcome(err.get("status") or 500))

    result = database_ok.get("result")
    if not result or not hasattr(result, "properties") or not isinstance(result.properties, list):
        raise DatabaseUnusable("Invalid database schema returned from Notion", TRY_AGAIN)

    # A column of another type is as unusable as a missing one: Notion refuses every save to it.
    found = {field.name: field.property_type for field in result.properties if getattr(field, "name", "")}
    missing_fields = [name for name, kind in DATABASE_FIELDS.items() if found.get(name, "") not in (kind, "")]
    missing_fields += [name for name in DATABASE_FIELDS if name not in found]

    # If any missing, raise error
    if len(missing_fields) > 0:
        value = ", ".join(missing_fields)
        raise DatabaseUnusable(f"Fields are missing: {value}", NEEDS_PERSON)

    return True


def _text_objects(text: str) -> list[dict]:
    """Split text into Notion text objects without dropping anything.

    Notion does not document whether an emoji counts as one or two characters. UTF-16
    units are the larger count, so a chunk measured that way fits under either rule.
    """
    chunks, start, size = [], 0, 0
    for index, char in enumerate(text):
        width = 2 if ord(char) > 0xFFFF else 1
        if size + width > TEXT_OBJECT_LIMIT:
            # Cut after a nearby space when there is one, so no word or joined emoji is broken.
            near = max(start, index - 200)
            cut = max(text.rfind(" ", near, index), text.rfind("\n", near, index)) + 1 or index
            chunks.append(text[start:cut])
            size = sum(2 if ord(c) > 0xFFFF else 1 for c in text[cut:index])
            start = cut
        size += width
    chunks.append(text[start:])
    return [{"text": {"content": chunk}} for chunk in chunks]


def _overflow_blocks(text_objects: list[dict]) -> list[dict]:
    """Page-body paragraphs for the text objects one property cannot hold."""
    rest = text_objects[TEXT_OBJECTS_PER_PROPERTY:]
    return [
        {"type": "paragraph", "paragraph": {"rich_text": rest[i : i + TEXT_OBJECTS_PER_PROPERTY]}}
        for i in range(0, len(rest), TEXT_OBJECTS_PER_PROPERTY)
    ]


def _build_notion_conversation_properties(conversation: Conversation) -> tuple[dict, str]:
    """Safely build Notion page properties and icon emoji from conversation."""
    structured = getattr(conversation, "structured", None)

    # Safe emoji extraction
    emoji = "🧠"
    if structured and getattr(structured, "emoji", None):
        try:
            emoji = structured.emoji.encode("latin1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError, AttributeError):
            emoji = str(structured.emoji)

    # Safe title
    conv_id = getattr(conversation, "id", None)
    if structured and getattr(structured, "title", None):
        title_text = str(structured.title)
    elif conv_id:
        title_text = f"Conversation {conv_id}"
    else:
        title_text = "Untitled Conversation"

    # Safe speaker count
    speakers_count = 0
    segments = getattr(conversation, "transcript_segments", None)
    if segments and isinstance(segments, list):
        valid_speakers = {s.speaker for s in segments if s and getattr(s, "speaker", None) is not None}
        speakers_count = len(valid_speakers)

    # Safe category
    category_name = "Other"
    if structured and getattr(structured, "category", None):
        category = structured.category
        # str() of the enum is "CategoryEnum.work". Notion refuses a comma in an option name.
        category_name = str(getattr(category, "value", category)).replace(",", " ").strip() or "Other"

    # Safe duration
    duration_seconds = 0
    started_at = getattr(conversation, "started_at", None)
    finished_at = getattr(conversation, "finished_at", None)
    if started_at is not None and finished_at is not None:
        try:
            delta = (finished_at - started_at).total_seconds()
            duration_seconds = max(0, int(delta))
        except (TypeError, AttributeError):
            duration_seconds = 0

    # Safe overview
    overview_text = ""
    if structured and getattr(structured, "overview", None):
        overview_text = str(structured.overview)

    properties = {
        "Title": {"title": _text_objects(title_text)},
        "Speakers": {"number": speakers_count},
        "Category": {"select": {"name": category_name}},
        "Duration (seconds)": {"number": duration_seconds},
        "Overview": {"rich_text": _text_objects(overview_text)},
    }
    return properties, emoji


def create_notion_row(
    notion_api_key: str,
    database_id: str,
    conversation: Conversation,
    timeout: float = DEFAULT_TIMEOUT,
    uid: str = "",
) -> str:
    """Add the conversation to the database, claim the page for it, and say how it ended."""
    try:
        validate_database(database_id, notion_api_key)
    except DatabaseUnusable as problem:
        return problem.outcome

    properties, emoji = _build_notion_conversation_properties(conversation)
    # A summary beyond 200,000 characters continues in the page itself.
    overview = properties["Overview"]["rich_text"]
    children = _overflow_blocks(overview)
    properties["Overview"]["rich_text"] = overview[:TEXT_OBJECTS_PER_PROPERTY]

    data = {
        "parent": {"database_id": database_id},
        "icon": {"type": "emoji", "emoji": emoji},
        "properties": properties,
    }
    if children:
        data["children"] = children
    try:
        resp = _post_page(data, notion_api_key, timeout)
        if resp.status_code == 400 and re.search("icon|emoji", _refusal(resp)[2]):
            # The icon is decoration: Notion accepts only some emoji, so save without it.
            del data["icon"]
            resp = _post_page(data, notion_api_key, timeout)
        # TODO: after, write inside the page the transcript and everything else.
        outcome = _outcome(resp.status_code)
        page_id = _safe_json(resp).get("id") if outcome == SAVED else None
        if uid and page_id:
            claim_notion_page(uid, page_id)
        return outcome
    except requests.RequestException:
        return TRY_AGAIN


def _refusal(resp: requests.Response) -> tuple[str, str, str]:
    """Notion's error code, the field it names, and its message. Only the first two may be logged."""
    body = _safe_json(resp)
    message = str(body.get("message") or "")
    path = re.search(r"body\.(?:properties|icon|parent|children)[\w.\[\]]*", message)
    named = next((name for name in DATABASE_FIELDS if name in message), "")
    return str(body.get("code") or ""), path.group(0) if path else named, message


def _notion_headers(notion_api_key: str) -> dict:
    return {
        'Authorization': f'Bearer {notion_api_key}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Notion-Version': '2022-06-28',
    }


def _post_page(data: dict, notion_api_key: str, timeout: float) -> requests.Response:
    resp = requests.post(
        'https://api.notion.com/v1/pages',
        json=data,
        headers=_notion_headers(notion_api_key),
        timeout=timeout,
    )
    code, field = ("", "") if 200 <= resp.status_code < 300 else _refusal(resp)[:2]
    print('create_notion_row:', resp.status_code, code, field)
    return resp
