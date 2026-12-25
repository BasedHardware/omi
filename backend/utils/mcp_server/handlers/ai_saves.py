"""``save_memory``: the one way an AI adds a fact or decision. The rules live in ``utils.memory.ai_saves``."""

from typing import Any, Dict, Optional

from fastapi import HTTPException

from utils.mcp_server.errors import ToolExecutionError, authorization_denied_error, raise_tool_error_from_http
from utils.memory import ai_saves
from utils.memory.product_authorization import ProductAuthorizationContext

SAVING_IS_OFF = (
    'The user has not let this app save to Omi. They can turn it on in the Omi app: Settings, Connect an Agent, '
    'What Your AI Saved. Tell them, and do not try again until they have.'
)


def save_memory(
    uid: str, arguments: Dict[str, Any], auth_context: Optional[ProductAuthorizationContext] = None
) -> Dict[str, Any]:
    if auth_context is None or not ai_saves.may_save(auth_context):
        raise authorization_denied_error(SAVING_IS_OFF)
    text, said_by = arguments.get('text'), arguments.get('said_by')
    replaces, keep_both = arguments.get('replaces'), arguments.get('keep_both', False)
    if not isinstance(text, str) or not text.strip():
        raise ToolExecutionError('text is required', code=-32602)
    if said_by not in ('user', 'other'):
        raise ToolExecutionError('said_by must be user or other', code=-32602)
    if not isinstance(keep_both, bool) or not (replaces is None or isinstance(replaces, str)):
        raise ToolExecutionError('replaces must be an id and keep_both true or false', code=-32602)
    try:
        return ai_saves.save(
            uid,
            auth_context,
            text=text,
            said_by_user=said_by == 'user',
            quote=arguments.get('quote'),
            topic=arguments.get('chat_topic'),
            replaces=replaces,
            keep_both=keep_both,
        )
    except ai_saves.SaveRefused as exc:
        raise ToolExecutionError(str(exc), code=-32602)
    except HTTPException as exc:
        raise_tool_error_from_http(exc)
