"""Low-cost sync choices: Parakeet-only STT, an attach-first target and one cheap title.

The segment code uses the first two when its ``redrive_mode`` is ``'minimal'``;
historical processing uses ``generate_title``. The task handler no longer reads
``redrive_mode`` from a payload.
"""

from __future__ import annotations

import contextvars
import json
import logging
from typing import Any, Callable, Optional

from config.prerecorded_stt import PrerecordedSTTService, TranscriptionOutcome
from config.stt_provider_policy import (
    PARAKEET_PROVIDER,
    STTServingSurface,
    normalized_stt_language,
    parakeet_supports_language,
    provider_is_enabled,
)

from database import conversations as conversations_db
from utils.byok import set_byok_keys
from utils.stt.outcomes import TranscriptionFailure
from utils.sync.clock_run import SYNC_CLOCK_RUN_FIELD
from utils.sync.live_overlap import compatible_capture

logger = logging.getLogger(__name__)

MINIMAL = 'minimal'
TITLE_FEATURE = 'sync_redrive_title'
PROVIDER_UNAVAILABLE = 'sync_minimal_provider_unavailable'
ATTACH_WINDOW_SECONDS = 600
_TRANSCRIPT_CHARS = 8000
_PROMPT = (
    'Write a short title (at most 8 words) and a one- or two-sentence overview for this recorded '
    'conversation, in the language it is spoken in. Reply with JSON only: {"title": "...", "overview": "..."}.'
    '\n\nTranscript:\n'
)


class ProviderUnavailable(TranscriptionFailure):
    """Typed retryable job failure; segment and gather boundaries re-raise it to the task handler."""

    def __init__(self) -> None:
        super().__init__(TranscriptionOutcome.UPSTREAM_ERROR, provider='parakeet', retryable=True)
        self.error_code = PROVIDER_UNAVAILABLE


def parakeet_service(req_language: str) -> tuple[str, str, str]:
    """Pin Parakeet, or fail retryably. Never select a paid provider.

    Falling back to the owner's paid language provider would be a later,
    explicit operator opt-in; this mode never makes that choice itself.
    """
    language = normalized_stt_language(req_language) or 'en'
    if provider_is_enabled(PARAKEET_PROVIDER, STTServingSurface.PRERECORDED) and parakeet_supports_language(
        STTServingSurface.PRERECORDED, language
    ):
        return PrerecordedSTTService.PARAKEET, language, 'parakeet'
    raise ProviderUnavailable()


def select_service(
    redrive_mode: Optional[str], req_language: str, dispatch: dict, select: Callable[[str], tuple]
) -> tuple:
    """Minimal pins Parakeet into ``dispatch['selected_service']``; otherwise the normal selection."""
    if redrive_mode != MINIMAL:
        return select(req_language)
    dispatch['selected_service'] = parakeet_service(req_language)
    return dispatch['selected_service']


def segment_target(
    redrive_mode: Optional[str],
    target_id: Optional[str],
    lineage_binding: Optional[str],
    uid: str,
    start: float,
    end: float,
    source: Any,
    client_device_id: Optional[str],
    is_locked: bool,
    clock_run: Optional[str] = None,
) -> Optional[str]:
    """The caller's explicit target wins; minimal mode adds an attach-first target."""
    if target_id or lineage_binding is not None or redrive_mode != MINIMAL:
        return target_id
    capture = {'source': getattr(source, 'value', source), 'client_device_id': client_device_id, 'is_locked': is_locked}
    if clock_run:
        capture[SYNC_CLOCK_RUN_FIELD] = clock_run
    return attach_target(uid, start, end, capture)


def attach_target(uid: str, start: float, end: float, capture: dict) -> Optional[str]:
    """Closest same-partition, non-deleted completed row within 10 minutes of the segment.

    A hint only: the assignment transaction re-reads the explicit target and
    owns deletion and provenance. Reuses the indexed temporal query shape.
    """

    def eligible(row: dict) -> bool:
        return (
            compatible_capture(row, capture)
            and not row.get('deleted')
            and not row.get('sync_merged_into')
            and row.get('status') == 'completed'
        )

    row = conversations_db.get_closest_conversation_to_timestamps(
        uid, int(start), int(end), window_seconds=ATTACH_WINDOW_SECONDS, eligible=eligible
    )
    return row['id'] if row else None


def _company_title_call(uid: str, prompt: str) -> Any:
    # Deferred like the pipeline's other leaf imports: stubbed coordinator
    # harnesses load this module without the LLM client stack.
    from utils.llm.clients import get_llm

    # Operator work never bills or routes through a user's own key: with no
    # BYOK key in scope get_llm stays on the company gpt-6-luna lane.
    set_byok_keys({})
    return get_llm('sync_redrive_title', uid=uid).invoke(prompt)


def generate_title(uid: str, transcript: str) -> tuple[str, str]:
    # A copied context keeps the BYOK reset local to this one call.
    reply = contextvars.copy_context().run(_company_title_call, uid, _PROMPT + transcript[:_TRANSCRIPT_CHARS])
    text = str(getattr(reply, 'content', reply))
    parsed = json.loads(text[text.index('{') : text.rindex('}') + 1])
    title, overview = str(parsed.get('title') or '').strip(), str(parsed.get('overview') or '').strip()
    if not title or not overview:
        raise ValueError('incomplete title response')
    return title[:120], overview[:600]
