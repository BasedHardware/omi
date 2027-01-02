import secrets
from typing import Annotated, Any, List

from fastapi import HTTPException, Request, APIRouter, Depends, Form, Header
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from redis.exceptions import RedisError
from requests.exceptions import RequestException

from db import (
    get_zapier_user_status,
    is_zapier_hook_delivered,
    mark_zapier_hook_delivered,
    store_zapier_connection,
    store_zapier_subscribes,
    get_zapier_subscribes,
    remove_zapier_subscribes,
)
from models import Conversation, ExternalIntegrationCreateConversation, EndpointResponse
# Fallback to direct package import when running outside parent package context (e.g. test harness)
try:
    from .client import get_zapier, get_omi
    from .models import ZapierSubcribeModel, ZapierCreateConversation, ZapierActionCreateConversation
    from .security import (
        CONNECTION_PREFIX, CSRF_COOKIE, connection_digest, connection_slot, connection_uid,
        consume_setup_nonce, delivery_uid, launch_uid, setup_form_binding, setup_form_claims,
        transport_health, zapier_api_uid,
    )
except (ImportError, ValueError):
    from zapier.client import get_zapier, get_omi
    from zapier.models import ZapierSubcribeModel, ZapierCreateConversation, ZapierActionCreateConversation
    from zapier.security import (
        CONNECTION_PREFIX, CSRF_COOKIE, connection_digest, connection_slot, connection_uid,
        consume_setup_nonce, delivery_uid, launch_uid, setup_form_binding, setup_form_claims,
        transport_health, zapier_api_uid,
    )

router = APIRouter()
# noinspection PyRedeclaration
templates = Jinja2Templates(directory="templates")


def response_setup_page(
    request: Request,
    uid: str,
    status: str,
    omi_token: str,
    connection_token: str = '',
    *,
    csrf: str = '',
    error_message: str = '',
    status_code: int = 200,
):
    return templates.TemplateResponse(
        request=request,
        name="setup_zapier.html",
        context={
            "uid": uid,
            "status": status or "",
            "omi_token": omi_token,
            "connection_token": connection_token,
            "csrf": csrf,
            "error_message": error_message,
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def _setup_link_error(request: Request, exc: HTTPException):
    return response_setup_page(
        request,
        uid='',
        status='',
        omi_token='',
        error_message='This setup link expired. Open Zapier setup again from the Omi app.',
        status_code=exc.status_code,
    )


router.add_api_route('/zapier/health', transport_health, include_in_schema=False)


@router.get('/setup-zapier', response_class=HTMLResponse, tags=['zapier'])
def setup_zapier_workflow(request: Request, uid: str = '', omi_token: str = ''):
    try:
        uid = launch_uid(request, uid, omi_token)
    except HTTPException as exc:
        return _setup_link_error(request, exc)
    status = get_zapier_user_status(uid)
    csrf = secrets.token_urlsafe(32)
    response = response_setup_page(request, uid, status, omi_token, csrf=csrf)
    response.set_cookie(
        CSRF_COOKIE, setup_form_binding(omi_token, csrf), max_age=600,
        path='/', secure=True, httponly=True, samesite='strict',
    )
    return response


def _change_connection(request: Request, uid: str, omi_token: str, csrf: str, *, enable: bool):
    try:
        claims = setup_form_claims(request, uid, omi_token, csrf)
        uid = claims['sub']
    except HTTPException as exc:
        return _setup_link_error(request, exc)
    current = connection_slot(uid)
    token = ''
    if enable:
        try:
            token = get_omi().issue_zapier_connection(omi_token)
            if connection_uid(token) != uid:
                raise ValueError('Exchange returned the wrong account')
        except (ValueError, RequestException, HTTPException):
            raise HTTPException(status_code=503, detail='Zapier credential issuance is unavailable') from None
    else:
        # Connecting spends the grant in the backend exchange above. Both services
        # share one Redis, so spending it again here would always fail.
        try:
            consume_setup_nonce(claims)
        except HTTPException as exc:
            if exc.status_code == 401:
                return _setup_link_error(request, exc)
            raise
    status = 'enabled' if enable else 'disabled'
    slot = connection_digest(token) if enable else CONNECTION_PREFIX + 'revoked:' + secrets.token_urlsafe(16)
    try:
        saved = store_zapier_connection(uid, status, slot, current)
    except RedisError:
        raise HTTPException(status_code=503, detail='Zapier connection storage is unavailable') from None
    if not saved:
        raise HTTPException(status_code=409, detail='Connection changed. Reopen setup from Omi.')
    response = response_setup_page(request, uid, status, '', token if enable else '')
    response.delete_cookie(CSRF_COOKIE, path='/', secure=True, httponly=True, samesite='strict')
    return response


@router.post('/zapier/connect', tags=['zapier'], response_model=EndpointResponse)
def connect(request: Request, uid: str = Form(''), omi_token: str = Form(''), csrf: str = Form('')):
    return _change_connection(request, uid, omi_token, csrf, enable=True)


@router.post('/zapier/disconnect', tags=['zapier'], response_model=EndpointResponse)
def disconnect(request: Request, uid: str = Form(''), omi_token: str = Form(''), csrf: str = Form('')):
    return _change_connection(request, uid, omi_token, csrf, enable=False)


@router.post('/zapier/trigger/subscribe', tags=['zapier'], response_model=EndpointResponse)
async def subscribe_zapier_trigger(subscriber: ZapierSubcribeModel, uid: Annotated[str, Depends(zapier_api_uid)]):
    """
    Subcribe a zapier trigger
    """

    if not subscriber or not subscriber.target_url or not subscriber.target_url.strip():
        raise HTTPException(status_code=400, detail='Target url is invalid.')

    target_url = subscriber.target_url.strip()
    if not (target_url.startswith("http://") or target_url.startswith("https://")):
        raise HTTPException(status_code=400, detail='Target url must start with http:// or https://')

    # Validate user status
    status = await run_in_threadpool(get_zapier_user_status, uid)
    if status != "enabled":
        raise HTTPException(status_code=401, detail="Unauthorized")

    await run_in_threadpool(store_zapier_subscribes, uid, target_url)
    return {}


@router.delete('/zapier/trigger/subscribe', tags=['zapier'], response_model=EndpointResponse)
async def unsubscribe_zapier_trigger(subscriber: ZapierSubcribeModel, uid: Annotated[str, Depends(zapier_api_uid)]):
    """
    Unsubcribe a zapier trigger
    """

    if not subscriber or not subscriber.target_url or not subscriber.target_url.strip():
        raise HTTPException(status_code=400, detail='Target url is invalid.')

    # Validate user status
    status = await run_in_threadpool(get_zapier_user_status, uid)
    if status != "enabled":
        raise HTTPException(status_code=401, detail="Unauthorized")

    await run_in_threadpool(remove_zapier_subscribes, uid, subscriber.target_url.strip())
    return {}


def _build_zapier_conversation_payload(conversation: Any) -> ZapierCreateConversation:
    if conversation is None:
        raise ValueError("Conversation cannot be None")

    # Safe emoji extraction
    emoji = "🧠"
    structured = getattr(conversation, "structured", None)
    if structured is not None:
        raw_emoji = getattr(structured, "emoji", None)
        if raw_emoji:
            try:
                emoji = str(raw_emoji).encode("latin1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError, AttributeError):
                emoji = str(raw_emoji)

    # Safe title
    title = ""
    if structured is not None and getattr(structured, "title", None):
        title = str(structured.title)
    if not title:
        title = "Omi Conversation"

    # Safe category
    category = "other"
    if structured is not None and getattr(structured, "category", None):
        cat = structured.category
        category = str(getattr(cat, "value", cat))

    # Safe speakers count
    segments = getattr(conversation, "transcript_segments", None) or []
    speakers_set = set()
    for seg in segments:
        if seg is None:
            continue
        spk = getattr(seg, "speaker", None)
        if spk is not None:
            speakers_set.add(spk)
        elif isinstance(seg, dict) and "speaker" in seg:
            speakers_set.add(seg["speaker"])
    speakers = len(speakers_set)

    # Safe duration
    started_at = getattr(conversation, "started_at", None)
    finished_at = getattr(conversation, "finished_at", None)
    duration = 0
    if started_at is not None and finished_at is not None:
        try:
            delta = (finished_at - started_at).total_seconds()
            duration = max(0, int(delta))
        except (TypeError, ValueError, AttributeError):
            duration = 0

    # Safe overview
    overview = ""
    if structured is not None and getattr(structured, "overview", None):
        overview = str(structured.overview)

    # Safe transcript
    transcript = ""
    if hasattr(conversation, "get_transcript") and callable(conversation.get_transcript):
        try:
            transcript = conversation.get_transcript() or ""
        except Exception:
            transcript = ""
    elif hasattr(conversation, "transcript"):
        transcript = str(getattr(conversation, "transcript", "") or "")

    return ZapierCreateConversation(
        icon={"type": "emoji", "emoji": f"{emoji}"},
        title=title,
        speakers=speakers,
        category=category,
        duration=duration,
        overview=overview,
        transcript=transcript,
    )


@router.get('/zapier/trigger/memory/sample', tags=['zapier'], response_model=List[ZapierCreateConversation])
async def get_trigger_conversation_sample(uid: Annotated[str, Depends(zapier_api_uid)]):
    """
    Get the latest conversation or a sample to fullfill the triggers On conversation created
    """

    # Default sample
    sample = ZapierCreateConversation(
        icon={
            "type": "emoji",
            "emoji": "🧠",
        },
        title='Omi\'s sammple memory',
        speakers=0,
        category="other",
        duration=300,
        overview="Meet Omi today, the world’s leading open-source AI wearables that revolutionize how you capture and manage conversations. Simply connect Omi to your mobile device and enjoy automatic, high-quality transcriptions of meetings, chats, and voice memos wherever you are.",
        transcript="User: Meet Omi today.",
    )

    # Get latest from Omi
    ok = get_omi().get_latest_conversation(uid)
    if isinstance(ok, dict) and "error" in ok:
        err = ok["error"]
        print(err)
        status_code = 500
        if isinstance(err, dict) and "status" in err:
            try:
                status_code = int(err["status"])
            except (ValueError, TypeError):
                status_code = 500
        raise HTTPException(status_code=status_code, detail='Can not create memory')

    conversation = ok.get("result") if isinstance(ok, dict) else None
    if conversation is not None:
        try:
            sample = _build_zapier_conversation_payload(conversation)
        except Exception as e:
            print(f"Error building sample conversation: {e}")

    return [sample]


@router.get('/zapier/me', tags=['zapier'], response_model=EndpointResponse)
async def auth_zapier_me(uid: Annotated[str, Depends(zapier_api_uid)]):
    """
    User - Zapier authentication status.
    """

    status = await run_in_threadpool(get_zapier_user_status, uid)
    if status != "enabled":
        raise HTTPException(status_code=401, detail="Unauthorized")

    return {}


@router.get('/setup/zapier', tags=['zapier'])
def is_setup_completed(request: Request, uid: str = '', omi_token: str = ''):
    """
    Check if the user has setup the Zapier plugin.
    """
    status = get_zapier_user_status(launch_uid(request, uid, omi_token, 'status'))
    return {'is_setup_completed': status == "enabled"}


@router.post('/zapier/memories', tags=['zapier'], response_model=EndpointResponse)
def zapier_conversations(
    conversation: Conversation,
    uid: Annotated[str, Depends(delivery_uid)],
    x_omi_idempotency_key: Annotated[str | None, Header()] = None,
):
    """
    The actual plugin that gets triggered when a conversation gets created, and adds the conversation to the Zapier.
    """

    # Not enabled Zapier plugin
    status = get_zapier_user_status(uid)
    if status != "enabled":
        return {}

    # Send to Zapier
    if not create_zapier_conversation(uid, conversation, x_omi_idempotency_key):
        # Omi delivers a 503 again.
        raise HTTPException(status_code=503, detail='Zapier is unavailable')

    return {}


@router.post('/zapier/action/memories', tags=['zapier'], response_model=EndpointResponse)
def zapier_action_conversations(
    create_conversation: ZapierActionCreateConversation, uid: Annotated[str, Depends(zapier_api_uid)]
):
    """
    Create new conversation by action from Zapier.
    """

    conversation = ExternalIntegrationCreateConversation(
        text=create_conversation.text,
        text_source=create_conversation.source,
        started_at=create_conversation.started_at,
        finished_at=create_conversation.finished_at,
        language=create_conversation.language,
        geolocation=create_conversation.geolocation,
    )

    ok = get_omi().create_conversation(conversation, uid)
    if isinstance(ok, dict) and "error" in ok:
        err = ok["error"]
        print(err)
        status_code = 500
        if isinstance(err, dict) and "status" in err:
            try:
                status_code = int(err["status"])
            except (ValueError, TypeError):
                status_code = 500
        raise HTTPException(status_code=status_code, detail='Can not create memory')

    return EndpointResponse(message="Your memories are synced with Omi.")


def create_zapier_conversation(uid: str, conversation: Conversation, delivery_key: str | None = None) -> bool:
    """Send the conversation until each hook gave a final answer. False when a hook should be tried again."""
    done = True
    subscribes = get_zapier_subscribes(uid) or []
    for sub in subscribes:
        target_url = sub.decode() if isinstance(sub, bytes) else str(sub)
        if not target_url or not target_url.strip():
            continue
        if delivery_key and is_zapier_hook_delivered(uid, delivery_key, target_url):
            continue

        try:
            data = _build_zapier_conversation_payload(conversation)
        except Exception as e:
            print(f"Error modeling zapier conversation: {e}")
            continue

        ok = get_zapier().send_hook_conversation_created(target_url, data)
        # with graceful error
        if isinstance(ok, dict) and "error" in ok:
            err = ok["error"]
            print(err)
            status = err.get("status") if isinstance(err, dict) else None
            if status == 410:
                # Zapier's answer for a Zap that was turned off or deleted: stop sending to this hook.
                remove_zapier_subscribes(uid, target_url)
            elif status is None or status >= 500 or status in (408, 425, 429):
                done = False
                continue
        if delivery_key:
            mark_zapier_hook_delivered(uid, delivery_key, target_url)

    return done
