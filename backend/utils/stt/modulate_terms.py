"""Velma-2 ``custom_terms``: the per-user vocabulary Omi sends to Modulate, batch and live.

Velma bills no fee for custom terms (https://platform.modulate.ai/pricing lists none). Soniox bills
context as input tokens on every request, so Omi never sends it vocabulary (see utils/stt/soniox.py).
"""

import json
from typing import Any, Final, List, Optional, Sequence

from utils.peer_socket import PROVIDER_CLOSE_SECONDS, close_within

# https://docs.modulate.ai/guides/stt-enrichment-features: at most 1,000 entries, and the term strings
# serialized as JSON under 8,000 characters. Our vocabulary is <= 100 terms of <= 50 characters, so
# these bounds only guard a malformed caller.
MODULATE_CUSTOM_TERMS_MAX: Final = 1000
MODULATE_CUSTOM_TERMS_MAX_CHARACTERS: Final = 8000


def modulate_custom_terms(terms: Optional[Sequence[Any]]) -> List[str]:
    """Leading terms inside Velma's limits; callers order them by authority."""
    kept: List[str] = []
    size = 2  # the enclosing brackets
    for term in terms or ():
        if not isinstance(term, str) or not term.strip():
            continue
        size += len(json.dumps(term, ensure_ascii=False)) + 2  # ', ' separator, conservatively
        if len(kept) == MODULATE_CUSTOM_TERMS_MAX or size >= MODULATE_CUSTOM_TERMS_MAX_CHARACTERS:
            break
        kept.append(term)
    return kept


def modulate_config(terms: Optional[Sequence[str]]) -> Optional[str]:
    """The JSON ``config`` Velma reads ``custom_terms`` from (batch form field, streaming first text
    frame); None when there is nothing to send, so the request is today's exactly."""
    kept = modulate_custom_terms(terms)
    return json.dumps({'custom_terms': kept}, ensure_ascii=False) if kept else None


async def send_modulate_config(ws: Any, terms: Optional[Sequence[str]]) -> None:
    """Velma streaming reads ``custom_terms`` only from a JSON first text frame sent before audio."""
    config = modulate_config(terms)
    if config is None:
        return
    try:
        await ws.send(config)
    except Exception:
        await close_within(ws, PROVIDER_CLOSE_SECONDS)
        raise
