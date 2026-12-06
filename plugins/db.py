import ast
import os
from typing import List, Optional

import redis

from models import TranscriptSegment

r = redis.Redis(
    host=os.getenv('REDIS_DB_HOST'),
    port=int(os.getenv('REDIS_DB_PORT')) if os.getenv('REDIS_DB_PORT') is not None else 6379,
    username='default',
    password=os.getenv('REDIS_DB_PASSWORD'),
    health_check_interval=30,
)


def try_catch_decorator(func):
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            print(f'Error calling {func.__name__}', e)
            return None

    return wrapper


# **********************************************************
# ************ BASIC AUTH PLUGIN (NOTION) UTILS ************
# **********************************************************
def store_notion_crm_api_key(uid: str, api_key: str):
    r.set(f'notion_crm_api_key:{uid}', api_key)


def store_notion_database_id(uid: str, database_id: str):
    r.set(f'notion_database_id:{uid}', database_id)


def get_notion_crm_api_key(uid: str) -> str:
    val = r.get(f'notion_crm_api_key:{uid}')
    return val.decode('utf-8') if val else None


# noinspection PyUnresolvedReferences
def get_notion_database_id(uid: str) -> str:
    val = r.get(f'notion_database_id:{uid}')
    return val.decode('utf-8') if val else None


def store_notion_state_token(state: str, signed_record: str, ttl: int):
    """Store a single-use Notion OAuth state record; it self-expires after ``ttl`` seconds."""
    r.setex(f'notion_state_token:{state}', ttl, signed_record)


def consume_notion_state_token(state: str) -> Optional[str]:
    """Consume a single-use Notion OAuth state, returning its record exactly once.

    A state is redeemable once, so the read and the removal must be one atomic
    operation: a separate GET then DELETE lets concurrent callbacks carrying the
    same state each read the value before either delete runs. GETDEL removes it
    atomically, so only the first callback receives the record; every later one
    sees None.
    """
    val = r.getdel(f'notion_state_token:{state}')
    return val.decode('utf-8') if val else None


# **********************************************************
# ************ ZAPIER UTILS ************
# **********************************************************
def store_zapier_user_status(uid: str, status: str, connection_id: str | None = None):
    status_key = f'zapier_user_status:{uid}'
    if connection_id is not None or status == 'disabled':
        r.mset({status_key: status, f'zapier_connection_id:{uid}': connection_id or ''})
    else:
        r.set(status_key, status)


def get_zapier_user_status(uid: str) -> str:
    val = r.get(f'zapier_user_status:{uid}')
    return val.decode('utf-8') if val else None


def get_zapier_connection_id(uid: str) -> str | None:
    status, connection_id = r.mget(f'zapier_user_status:{uid}', f'zapier_connection_id:{uid}')
    return connection_id.decode('utf-8') if status == b'enabled' and connection_id else None


def get_zapier_subscribes(uid: str):
    return r.smembers(f'zapier_subscribes:{uid}')


def store_zapier_subscribes(uid: str, target_url: str):
    r.sadd(f'zapier_subscribes:{uid}', target_url)


def remove_zapier_subscribes(uid: str, target_url: str):
    r.srem(f'zapier_subscribes:{uid}', target_url)


# **********************************************************
# ************ MULTION UTILS ************
# **********************************************************


def store_multion_user_id(uid: str, user_id: str):
    r.set(f'multion_user_id:{uid}', user_id)


def get_multion_user_id(uid: str) -> str:
    result = r.get(f'multion_user_id:{uid}')
    return result.decode('utf-8') if result else None


# *******************************************************
# ************ MENTOR PLUGIN UTILS ***********
# *******************************************************


def get_upsert_segment_to_transcript_plugin(
    plugin_id: str, session_id: str, new_segments: list[TranscriptSegment]
) -> List[dict]:
    key = f'plugin:{plugin_id}:session:{session_id}:transcript_segments'
    raw = r.get(key)
    if not raw:
        segments = []
    else:
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8')
        try:
            parsed = ast.literal_eval(raw)
            if isinstance(parsed, list):
                segments = [
                    elem for elem in parsed
                    if isinstance(elem, dict) and all(k in elem for k in ('text', 'speaker', 'is_user', 'start', 'end'))
                ]
            else:
                segments = []
        except (ValueError, SyntaxError):
            segments = []

    segments.extend([segment.dict() for segment in new_segments])

    # keep 1000
    if len(segments) > 1000:
        segments = segments[-1000:]

    r.set(key, str(segments))

    # expire 5m
    r.expire(key, 60 * 5)

    valid_result = []
    for segment in segments:
        try:
            valid_result.append(TranscriptSegment(**segment))
        except Exception:
            continue
    return valid_result
