"""Per-user Modulate batch language hint resolution.

Honors ``users/{uid}.transcription_preferences.single_language_mode``:
- When ``single_language_mode`` is true and ``users/{uid}.language`` maps to a
  supported Velma-2 ISO 639-1 code, returns that code.
- When ``single_language_mode`` is false/missing, or the language is unmapped,
  returns None so Velma-2 runs per-utterance auto-detection.
- On read timeout/failure, fails open to None (auto-detect) and records fallback.
"""

import asyncio
from typing import Any, Mapping, Optional

from config.stt_provider_policy import modulate_language_hint
from database.users import get_user_transcription_preferences
from utils.executors import db_executor, run_blocking
from utils.observability.fallback import record_fallback

LANGUAGE_PREF_TIMEOUT_SECONDS = 0.75


def language_hint_from_preferences(prefs: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Return the Modulate ISO 639-1 hint from a user preferences dict, or None for auto-detect."""
    if not isinstance(prefs, Mapping) or not prefs.get('single_language_mode'):
        return None
    raw = prefs.get('language')
    return modulate_language_hint(raw if isinstance(raw, str) else None)


def resolve_user_modulate_language_hint(uid: Optional[str]) -> Optional[str]:
    """Synchronous lookup of the user's single-language Modulate hint; fails open to auto-detect."""
    if not uid:
        return None
    try:
        prefs = get_user_transcription_preferences(uid)
    except Exception:
        record_fallback(
            component='stt_prerecorded',
            from_mode='single_language_hint',
            to_mode='auto_detect',
            reason='dependency_unavailable',
            outcome='degraded',
        )
        return None
    return language_hint_from_preferences(prefs)


async def batch_modulate_language_hint(uid: Optional[str]) -> Optional[str]:
    """Async lookup of the user's single-language Modulate hint; fails open to auto-detect."""
    if not uid:
        return None
    try:
        prefs = await asyncio.wait_for(
            run_blocking(db_executor, get_user_transcription_preferences, uid),
            timeout=LANGUAGE_PREF_TIMEOUT_SECONDS,
        )
    except Exception:
        record_fallback(
            component='stt_prerecorded',
            from_mode='single_language_hint',
            to_mode='auto_detect',
            reason='dependency_unavailable',
            outcome='degraded',
        )
        return None
    return language_hint_from_preferences(prefs)
