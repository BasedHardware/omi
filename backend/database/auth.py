import logging
import re
import uuid
from typing import Any, Dict, Optional, cast

import firebase_admin
from firebase_admin import auth
from requests.exceptions import Timeout as RequestsTimeout

from database._client import get_firestore_client
from database.redis_db import cache_user_name
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, budgeted_document_get

logger = logging.getLogger(__name__)


def _firebase_get_user(uid: str, *, timeout: Optional[float] = None) -> Any:
    """Wrap firebase_admin.auth.get_user at the SDK boundary.

    firebase_admin.auth ships incomplete type stubs; its UserRecord fields
    surface as partially-unknown. Sealing the call here lets callers treat the
    result as Any and read fields without propagating Unknown. Firebase Auth
    takes its HTTP timeout from the app, so budgeted reads use a short-lived
    app configured with the remaining request time.
    """
    if timeout is None:
        return auth.get_user(uid)  # type: ignore[reportUnknownMemberType]  # firebase_admin.auth stub gap

    default_app: Any = firebase_admin.get_app()
    options: Dict[str, Any] = dict(default_app.options)
    options['httpTimeout'] = timeout
    bounded_app: Any = firebase_admin.initialize_app(
        default_app.credential,
        options=options,
        name=f'omi-user-name-{uuid.uuid4().hex}',
    )
    try:
        return auth.get_user(uid, app=bounded_app)  # type: ignore[reportUnknownMemberType]  # firebase_admin.auth stub gap
    finally:
        firebase_admin.delete_app(bounded_app)


def _is_timeout_error(error: BaseException) -> bool:
    """Recognize direct and Firebase-wrapped HTTP/RPC timeouts."""
    pending = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, (TimeoutError, RequestsTimeout)) or type(current).__name__ == 'DeadlineExceeded':
            return True
        cause = getattr(current, 'cause', None)
        if isinstance(cause, BaseException):
            pending.append(cause)
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)
    return False


def get_user_from_uid(uid: str, *, budget: Optional[ListReadBudget] = None) -> Optional[Dict[str, Any]]:
    try:
        if not uid:
            raw_user: Any = None
        elif budget is not None:
            raw_user = _firebase_get_user(uid, timeout=budget.rpc_timeout())
            budget.check()
        else:
            raw_user = _firebase_get_user(uid)
    except ListReadBudgetExhausted:
        raise
    except Exception as e:
        if budget is not None and _is_timeout_error(e):
            budget.mark_exhausted('deadline')
            raise ListReadBudgetExhausted('deadline') from e
        logger.error('Firebase user read failed: %s', type(e).__name__)
        raw_user = None
    if not raw_user:
        return None

    user: Any = raw_user

    return {
        'uid': user.uid,
        'email': user.email,
        'email_verified': user.email_verified,
        'phone_number': user.phone_number,
        'display_name': user.display_name,
        'photo_url': user.photo_url,
        'disabled': user.disabled,
    }


# Only the first profile line may declare identity. Requiring a complete name
# bullet or an explicit "is" clause avoids treating arbitrary biography prose as
# a name. The optional parenthesized spelling supports bilingual identities.
_PROFILE_IDENTITY = re.compile(
    r"- (?P<name>[A-Z\u3400-\u9fff\u3040-\u30ff\uac00-\ud7a3][\w'-]+(?: [A-Z\u3400-\u9fff\u3040-\u30ff\uac00-\ud7a3][\w'-]+){0,2}?)"
    r"(?: [（(][\w '\-]+[）)])?(?: is .+)?"
)


def _profile_name(profile_text: object) -> Optional[str]:
    if not isinstance(profile_text, str) or not profile_text:
        return None
    first_line = profile_text.splitlines()[0].strip()
    match = _PROFILE_IDENTITY.fullmatch(first_line)
    return match.group('name') if match else None


def _get_firestore_user_full_name(
    uid: str, *, firestore_client: Any = None, budget: Optional[ListReadBudget] = None
) -> Optional[str]:
    """Resolve the explicit profile name before its first-line AI identity bullet, every word of it."""
    try:
        client = firestore_client if firestore_client is not None else get_firestore_client()
        user_ref = client.collection('users').document(uid)
        user_doc = budgeted_document_get(user_ref, budget) if budget is not None else user_ref.get()
        if budget is not None:
            budget.check()
        if getattr(user_doc, "exists", False):
            raw: object = user_doc.to_dict()
            data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
            name = data.get('name')
            if name and isinstance(name, str):
                return name
            ai_profile = data.get('ai_user_profile')
            if isinstance(ai_profile, dict):
                profile = cast(Dict[str, Any], ai_profile)
                return _profile_name(profile.get('profile_text'))
    except ListReadBudgetExhausted:
        raise
    except Exception as e:
        logger.error(f"Firestore user name lookup failed: {e}")
    return None


def get_user_name(uid: str, use_default: bool = True, *, budget: Optional[ListReadBudget] = None) -> Optional[str]:
    """Owner first name: Firebase, explicit Firestore name, then AI identity line.

    Callers share this precedence and the existing one-hour name cache. Unknown
    identities preserve the historical ``use_default`` contract.
    """
    user = get_user_from_uid(uid, budget=budget) if budget is not None else get_user_from_uid(uid)
    display_name_raw = user.get('display_name') if user else None
    name = display_name_raw.split(' ')[0] if display_name_raw else None
    if not name or name == 'AnonymousUser':
        full_name = (
            _get_firestore_user_full_name(uid, budget=budget)
            if budget is not None
            else _get_firestore_user_full_name(uid)
        )
        name = full_name.split(' ')[0] if full_name else None
    if name:
        cache_user_name(uid, name, ttl=60 * 60)
        return name
    return 'The User' if use_default else None


def get_user_full_name(uid: str) -> Optional[str]:
    """Owner name with every word, from the sources ``get_user_name`` reads, in its order.

    For callers that compare whole names, such as a transcript's "Jane Doe:" speaker
    label; ``get_user_name`` keeps only the first word. None when no source has one.
    Not cached: the name cache holds first names.
    """
    user = get_user_from_uid(uid)
    display_name = (user.get('display_name') or '').strip() if user else ''
    if display_name and display_name != 'AnonymousUser':
        return display_name
    return (_get_firestore_user_full_name(uid) or '').strip() or None
