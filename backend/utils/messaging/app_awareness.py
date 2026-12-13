"""Opt-in app-side continuity. Off-cohort mobile never calls this module's IO."""

from database.messaging import MessagingStore
from utils.executors import db_executor, run_blocking
from utils.messaging.access import require_app_access as require_access
from utils.messaging.history import history_tool
from utils.messaging.projection import SurfaceRuntime


async def prepare(uid, session, principal):
    try:
        await run_blocking(db_executor, require_access, uid)
    except PermissionError:
        return None, None
    runtime = SurfaceRuntime(
        'app',
        '',
        principal,
        (history_tool(uid),),
        (),
        session_id=session.id,
    )
    return runtime, await run_blocking(db_executor, MessagingStore)


async def record(store, uid, session_id, message):
    await run_blocking(
        db_executor,
        store.append_event,
        uid,
        session_id,
        {
            'id': message.id,
            'kind': 'message',
            'at': message.created_at.isoformat(),
            'role': 'assistant' if message.sender == 'ai' else 'user',
            'content': message.text,
        },
    )
