"""Kill switches for work that runs only for owners who use its output.

Each switch is read at the call, never at import, so a Cloud Run env flip takes
effect on the next request or job tick.

- ``OMI_MEMORY_L1_ACTIVE_ONLY_ENABLED`` (default on): background L1 memory
  extraction runs only for owners with recent hosted-MCP or Chat activity.
  False restores extraction for every owner.
- ``OMI_KG_PRUNE_ENABLED`` (default on): prune retracted memory citations from
  the owner's knowledge graph. False pauses the prune and its whole-graph reads;
  a deleted memory's entities then stay in the graph Chat traverses, so the
  default stays on until that trade-off is accepted.
- ``OMI_DAILY_SUMMARY_ENGAGED_ONLY_ENABLED`` (default on): the scheduled daily
  recap is generated only for owners who read a recap recently. On-demand
  generation is never gated. False restores the recap for every recipient.
- ``OMI_DESKTOP_OCR_EMBED_ENABLED`` (default off): company-paid Gemini
  ``RETRIEVAL_DOCUMENT`` embeddings for desktop screen OCR. Off answers a typed
  non-retryable 402; desktop Rewind keeps local keyword search. True restores
  the cloud embedding.

Activity is a 14-day window. Until markers have been written for a full window
the gates admit every owner (``utils.feature_activity``).
"""

from __future__ import annotations

from config.refactor_modes import default_off, default_on

MEMORY_L1_ACTIVE_ONLY_ENV = 'OMI_MEMORY_L1_ACTIVE_ONLY_ENABLED'
KG_PRUNE_ENV = 'OMI_KG_PRUNE_ENABLED'
DAILY_SUMMARY_ENGAGED_ONLY_ENV = 'OMI_DAILY_SUMMARY_ENGAGED_ONLY_ENABLED'
DESKTOP_OCR_EMBED_ENV = 'OMI_DESKTOP_OCR_EMBED_ENABLED'

ACTIVITY_WINDOW_SECONDS = 14 * 24 * 60 * 60

# Activity features. A closed set: each is a Redis key suffix.
MCP = 'mcp'
CHAT = 'chat'
DAILY_SUMMARY = 'daily_summary'
FEATURES = frozenset({MCP, CHAT, DAILY_SUMMARY})


def memory_l1_active_only_enabled() -> bool:
    return default_on(MEMORY_L1_ACTIVE_ONLY_ENV)


def kg_prune_enabled() -> bool:
    return default_on(KG_PRUNE_ENV)


def daily_summary_engaged_only_enabled() -> bool:
    return default_on(DAILY_SUMMARY_ENGAGED_ONLY_ENV)


def desktop_ocr_embed_enabled() -> bool:
    return default_off(DESKTOP_OCR_EMBED_ENV)
