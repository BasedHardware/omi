"""STT keyterms from the one per-user vocabulary; never a live-session dependency."""

import asyncio
import os

from utils.executors import db_executor, run_blocking
from utils.llm.known_spellings import user_vocabulary
from utils.observability.fallback import record_fallback

# A connect waits at most this long; past it the connect keeps the caller's terms.
KEYTERMS_TIMEOUT_SECONDS = 0.75


def enabled() -> bool:
    """Ops kill switch: false restores the caller's own terms and sends Modulate no custom_terms.

    Soniox never receives vocabulary (it bills context tokens per request; see utils/stt/soniox.py).
    """
    return os.getenv('DREAM_AGENT_VOCABULARY_STT', 'true').lower() == 'true'


async def keyterms(uid, existing, *, component='stt_live_session'):
    if not enabled():
        return existing
    try:
        vocabulary = await asyncio.wait_for(
            # A failed source read is a Firestore degradation, not an STT one: keep it off the
            # stt_live_session failover channel (only the whole read timing out lands there).
            run_blocking(db_executor, user_vocabulary, uid, existing, component='firestore_read', shared_seed=True),
            timeout=KEYTERMS_TIMEOUT_SECONDS,
        )
        return vocabulary.terms()
    except Exception:
        record_fallback(
            component=component,
            from_mode='vocabulary',
            to_mode='existing_terms',
            reason='dependency_unavailable',
            outcome='degraded',
        )
        return existing


async def batch_custom_terms(uid: str) -> list[str]:
    """Modulate batch ``custom_terms`` for one unit: the same vocabulary, preferences read here.

    Off or a slow/failed read sends no terms, which is today's request exactly.
    """
    return await keyterms(uid, None, component='batch_provider_stt') or []
