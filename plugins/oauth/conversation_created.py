import re

import requests
import templates as templates
from db import *
from fastapi import HTTPException, Request, APIRouter
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from models import Conversation, EndpointResponse

try:
    from .client import get_notion, DEFAULT_TIMEOUT, _safe_json
except (ImportError, ValueError):
    from oauth.client import get_notion, DEFAULT_TIMEOUT, _safe_json

router = APIRouter()
# noinspection PyRedeclaration
templates = Jinja2Templates(directory="templates")

# https://developers.notion.com/reference/request-limits
TEXT_OBJECT_LIMIT = 2000
TEXT_OBJECTS_PER_PROPERTY = 100

DATABASE_FIELDS = ("Title", "Speakers", "Category", "Duration (seconds)", "Overview")


@router.get('/setup-notion-crm', response_class=HTMLResponse, tags=['notion'])
async def setup_notion_crm(request: Request, uid: str):
    """
    Simple setup page Form page for Notion CRM plugin.
    """
    if not uid:
        raise HTTPException(status_code=400, detail='UID is required')
    oauth_url = get_notion().get_oauth_url(uid)
    return templates.TemplateResponse("setup_notion_crm.html", {"request": request, "uid": uid, "oauth_url": oauth_url})


def response_setup_notion_crm_page(request: Request, uid: str, err: str):
    if not uid:
        raise HTTPException(status_code=400, detail='UID is required')
    oauth_url = get_notion().get_oauth_url(uid)
    return templates.TemplateResponse(
        "setup_notion_crm.html",
        {
            "request": request,
            "uid": uid,
            "oauth_url": oauth_url,
            "error_message": err if err != "" else None,
        },
    )


@router.get('/auth/notion/callback', response_class=HTMLResponse, tags=['notion'])
async def callback_auth_notion_crm(request: Request, state: str, code: str):
    """
    Callback from Notion Oauth.
    """

    # Consume the state atomically: it is single-use, so a replayed callback
    # finds no record and is rejected here, before any token exchange.
    uid = get_notion().consume_state_token(state)
    if not uid:
        raise HTTPException(status_code=400, detail='Invalid OAuth state')

    # Get access token
    oauth_ok = get_notion().get_access_token(code)
    if not isinstance(oauth_ok, dict) or "error" in oauth_ok:
        err = oauth_ok.get("error", {}) if isinstance(oauth_ok, dict) else {}
        print(f"Error: HTTP_{err.get('status')}")
        return response_setup_notion_crm_page(
            request, uid, f"Something went wrong. Please try again! \n (code: 400001)"
        )

    oauth = oauth_ok.get("result")
    if not oauth or not hasattr(oauth, "access_token"):
        return response_setup_notion_crm_page(
            request, uid, f"Something went wrong. Please try again! \n (code: 400001)"
        )

    # Validate access token
    access_token = oauth.access_token
    if oauth.access_token == "":
        return response_setup_notion_crm_page(
            request, uid, f"Something went wrong. Please try again! \n (code: 400002)"
        )

    # Get database to create creds_notion_crm
    databases_ok = get_notion().get_databases_edited_time_desc(access_token)
    if not isinstance(databases_ok, dict) or "error" in databases_ok:
        err = databases_ok.get("error", {}) if isinstance(databases_ok, dict) else {}
        print(f"Error: HTTP_{err.get('status')}")
        return response_setup_notion_crm_page(
            request, uid, f"Something went wrong. Please try again! \n (code: 400003)"
        )

    # Pick top
    databases = databases_ok.get("result", [])
    if not isinstance(databases, list) or len(databases) == 0 or getattr(databases[0], "id", "") == "":
        return response_setup_notion_crm_page(
            request, uid, f"There is no database. Please try again!  \n (code: 400004)"
        )
    database_id = databases[0].id

    # Validate the database
    try:
        ok = validate_database(database_id, access_token)
        if not ok:
            return response_setup_notion_crm_page(
                request, uid, "Something went wrong. Please try again! \n (code: 400005)"
            )
    except HTTPException:
        return response_setup_notion_crm_page(
            request, uid, "Something went wrong. Please try again! \n (code: 400005)"
        )

    # Save
    store_notion_crm_api_key(uid, access_token)
    store_notion_database_id(uid, database_id)
    return templates.TemplateResponse("okpage.html", {"request": request, "uid": uid})


@router.get('/setup/notion-crm', tags=['notion'])
def is_setup_completed(uid: str):
    """
    Check if the user has setup the Notion CRM plugin.
    """
    notion_api_key = get_notion_crm_api_key(uid)
    notion_database_id = get_notion_database_id(uid)
    return {'is_setup_completed': notion_api_key is not None and notion_database_id is not None}


@router.post('/notion-crm', tags=['notion'], response_model=EndpointResponse)
def notion_crm(conversation: Conversation, uid: str):
    """
    The actual plugin that gets triggered when a conversation gets created, and adds the conversation to the Notion CRM.
    """
    notion_api_key = get_notion_crm_api_key(uid)
    if not notion_api_key:
        return {'message': 'Your Notion CRM plugin is not setup properly. Check your plugin settings.'}

    create_notion_row(notion_api_key, get_notion_database_id(uid), conversation)

    return {}


def validate_database(database_id: str, notion_api_key: str):
    # Validate table exists and has correct fields
    database_ok = get_notion().get_database(database_id, notion_api_key)
    if not isinstance(database_ok, dict) or "error" in database_ok:
        err = database_ok.get("error", {}) if isinstance(database_ok, dict) else {}
        raise HTTPException(status_code=400, detail=f"Something went wrong.\n{err}")

    result = database_ok.get("result")
    if not result or not hasattr(result, "properties") or not isinstance(result.properties, list):
        raise HTTPException(status_code=400, detail="Invalid database schema returned from Notion")

    # Use set to optimize exists validating
    property_set = set()
    for field in result.properties:
        if hasattr(field, "name") and field.name:
            property_set.add(field.name)

    # Collect all miss fields
    missing_fields = []
    for field in DATABASE_FIELDS:
        if field not in property_set:
            missing_fields.append(field)

    # If any missing, raise error
    if len(missing_fields) > 0:
        value = ", ".join(missing_fields)
        raise HTTPException(status_code=400, detail=f"Fields are missing: {value}")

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
        valid_speakers = {
            s.speaker for s in segments if s and getattr(s, "speaker", None) is not None
        }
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
) -> bool:
    # Validate table exists and has correct fields
    try:
        ok = validate_database(database_id, notion_api_key)
        if not ok:
            return False
    except HTTPException:
        return False
    except Exception:
        return False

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
        return 200 <= resp.status_code < 300
    except requests.RequestException:
        return False


def _refusal(resp: requests.Response) -> tuple[str, str, str]:
    """Notion's error code, the field it names, and its message. Only the first two may be logged."""
    body = _safe_json(resp)
    message = str(body.get("message") or "")
    path = re.search(r"body\.(?:properties|icon|parent|children)[\w.\[\]]*", message)
    named = next((name for name in DATABASE_FIELDS if name in message), "")
    return str(body.get("code") or ""), path.group(0) if path else named, message


def _post_page(data: dict, notion_api_key: str, timeout: float) -> requests.Response:
    resp = requests.post(
        'https://api.notion.com/v1/pages',
        json=data,
        headers={
            'Authorization': f'Bearer {notion_api_key}',
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Notion-Version': '2022-06-28',
        },
        timeout=timeout,
    )
    code, field = ("", "") if 200 <= resp.status_code < 300 else _refusal(resp)[:2]
    print('create_notion_row:', resp.status_code, code, field)
    return resp
