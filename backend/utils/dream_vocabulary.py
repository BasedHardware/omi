"""STT keyterms from the one per-user vocabulary; never a live-session dependency."""

import asyncio
import os

from utils.executors import db_executor, run_blocking
from utils.llm.known_spellings import user_vocabulary
from utils.observability.fallback import record_fallback

# A connect waits at most this long; a slow read finishes in the background and
# fills the shared memory-term cache for the next connect.
KEYTERMS_TIMEOUT_SECONDS = 0.75


def enabled() -> bool:
    """Ops kill switch: false restores the caller's own terms and sends no Soniox context."""
    return os.getenv('DREAM_AGENT_VOCABULARY_STT', 'true').lower() == 'true'


async def keyterms(uid, existing):
    if not enabled():
        return existing
    try:
        vocabulary = await asyncio.wait_for(
            run_blocking(db_executor, user_vocabulary, uid, existing, component='stt_live_session', shared_seed=True),
            timeout=KEYTERMS_TIMEOUT_SECONDS,
        )
        return vocabulary.terms()
    except Exception:
        record_fallback(
            component='stt_live_session',
            from_mode='vocabulary',
            to_mode='existing_terms',
            reason='dependency_unavailable',
            outcome='degraded',
        )
        return existing
