"""The owner's output language for the outline's titles and lines (#27805).

The outline pass runs on every builder pass, so the preference read is reused for ten minutes per process, the
same window as the capture time zone. A changed preference reaches new titles within that window."""

from utils.conversations.v3 import outline
from utils.executors import db_executor, run_blocking
from utils.llm.output_language import language_preference


def cached_language_preference(uid: str) -> str:
    try:
        from database.cache import get_memory_cache

        key = f'output_language_preference:{uid}'
        return get_memory_cache().get_or_fetch(key, lambda: language_preference(uid), ttl=600) or ''
    except Exception:
        return language_preference(uid)  # No process cache: the plain read, which never fails the artifact.


async def pin(uid, groups):
    """Pin every stretch of a pass to its resolved output language before its outline messages are built."""
    if not groups:
        return
    preference = await run_blocking(db_executor, cached_language_preference, uid)
    for group in groups:
        outline.pin_language(group, preference)
