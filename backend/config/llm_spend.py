"""Kill switches for the W12 OpenAI spend cuts.

Each lever is independently reversible through its env key; defaults follow the
reviewed risk class: zero-output-risk cuts default on, semantic prompt edits
default off until their eval is accepted.
"""

import os

from config.policy.batch import cohort_bucket
from config.refactor_switches import default_on as rollout_default_on

_FALSE_WORDS = frozenset({'false', '0', 'off', 'no'})
_TRUE_WORDS = frozenset({'true', '1', 'on', 'yes'})


def memory_model_call_reuse_enabled() -> bool:
    """Rollback only redundant memory calls, leaving routing and exact checkpoints intact."""
    return os.getenv('MEMORY_MODEL_CALL_REUSE_ENABLED', 'true').strip().lower() not in _FALSE_WORDS


def memory_l1_prompt_schema_trim_enabled() -> bool:
    """Omit only fields recomputed by the server from the generation schema."""
    return os.getenv('MEMORY_L1_PROMPT_SCHEMA_TRIM_ENABLED', 'true').strip().lower() not in _FALSE_WORDS


def vertex_embedding_dedupe_enabled() -> bool:
    """Reuse successful, exact-input Vertex embeddings for the same owner."""
    return os.getenv('VERTEX_EMBEDDING_DEDUPE_ENABLED', 'true').strip().lower() not in _FALSE_WORDS


def topic_deterministic_short_enabled() -> bool:
    """Answer very short topic requests deterministically without an LLM call."""
    return rollout_default_on(
        'CONVERSATION_TOPIC_DETERMINISTIC_SHORT_ENABLED',
        os.getenv('CONVERSATION_TOPIC_DETERMINISTIC_SHORT_ENABLED', 'true').strip().lower() not in _FALSE_WORDS,
    )


def outline_cache_prefix_enabled() -> bool:
    """Default on. Revert to the legacy wire prompt and cache policy with OMI_OUTLINE_CACHE_PREFIX=off."""
    return os.getenv('OMI_OUTLINE_CACHE_PREFIX', 'on').strip().lower() not in _FALSE_WORDS


def background_outline_flex_enabled() -> bool:
    """Default on: scoped background V3 outline and summary Flex. LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX=off rolls back."""
    return background_flex_retry_enabled() and (
        os.getenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'on').strip().lower() not in _FALSE_WORDS
    )


def background_flex_retry_enabled() -> bool:
    """Restore legacy Flex-first dispatch with LLM_GATEWAY_BACKGROUND_FLEX_RETRY=off."""
    return os.getenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', 'true').strip().lower() not in _FALSE_WORDS


def v3_summary_first_open_gating_enabled() -> bool:
    """Retired (SCA-3677): the first-open gating opt-in never left default off, and OMI_V3_UNOPENED_DELAY
    (SCA-3655) supersedes it. Always off; delete with its remaining call sites once SCA-3655 lands."""
    return False


def pinecone_enabled() -> bool:
    """Pinecone Exit kill switch (OMI_PINECONE_ENABLED, default off).

    Off: no Pinecone RPC, no summary/query embedding and no ns1 metadata LLM
    call; readers serve Typesense and Firestore lexical/recency results.
    true/1/on/yes restores the legacy vector paths unchanged.
    """
    return os.getenv('OMI_PINECONE_ENABLED', 'false').strip().lower() in _TRUE_WORDS


def v3_outline_compact_reuse_enabled() -> bool:
    """Default on: v3 outline settled/growth reuse, compact cached prefix and transcript cache breakpoint.

    OMI_V3_OUTLINE_COMPACT_REUSE=off restores the previous outline prompt, cache request and cache lookup."""
    return os.getenv('OMI_V3_OUTLINE_COMPACT_REUSE', 'on').strip().lower() not in _FALSE_WORDS


def v3_outline_incremental_percent() -> float:
    """OMI_V3_OUTLINE_INCREMENTAL_PERCENT (default 0): owners whose grown outlines continue from the stored one.

    Anything but a number from 0 to 100 is 0, and so is compact reuse off: this continues that switch's baseline."""
    try:
        percent = float(os.getenv('OMI_V3_OUTLINE_INCREMENTAL_PERCENT', '0'))
    except ValueError:
        return 0.0
    return percent if 0 <= percent <= 100 and v3_outline_compact_reuse_enabled() else 0.0


def v3_outline_incremental_enabled(uid: str) -> bool:
    percent = v3_outline_incremental_percent()
    return percent > 0 and cohort_bucket(uid, 'v3_outline_incremental_v1') < percent


def outline_replay_enabled() -> bool:
    return os.getenv('OMI_V3_OUTLINE_REPLAY', 'on').strip().lower() not in _FALSE_WORDS


def v3_unopened_delay_enabled() -> bool:
    """Admit new automatic conversations to the bounded first-open delay."""
    return os.getenv('OMI_V3_UNOPENED_DELAY', '').strip().lower() in _TRUE_WORDS
