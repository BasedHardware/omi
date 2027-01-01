"""Legacy held-summary leases and charge bounds. New admissions ended with K-066."""

import math
from typing import Any, TypeGuard

FIELD = 'held_backlog_capture'

# One charged attempt is bounded, so its price is a ceiling rather than an average. The claim refuses a
# longer recording before charging. The callback refuses a longer transcript before any model call. The
# relevance and notes dispatches each have an output cap, make no agentic, escalated, rerouted or
# SDK-retried call, and run only on the priced managed route.
MAX_DURATION_SECONDS = 2 * 3600
MAX_TRANSCRIPT_CHARS = 200_000
MAX_OUTPUT_TOKENS = 8_192
MAX_DISCARD_OUTPUT_TOKENS = 2_048
PRICED_ROUTE = ('gpt-6-luna', 'openai')
# The worst case of one attempt at those bounds, at list rates (config/rate_card_v*.json): the relevance
# check and the notes call, each with one gateway retry, plus 20% for the small title and speaker calls.
# Each charge stores the price it paid. tests/unit/test_enrichment_held_backlog.py recomputes the bound.
ATTEMPT_MICRO_USD = 150_000
# Charges per conversation revision. A timeout, crash or rollback never refunds a charge.
MAX_CHARGED_ATTEMPTS = 2


class OverBound(RuntimeError):
    """The transcript exceeds the bound its charge priced. Raised before any model call."""


def check_transcript(conversation: Any) -> None:
    segments = getattr(conversation, 'transcript_segments', None) or []
    if sum(len(getattr(segment, 'text', None) or '') for segment in segments) > MAX_TRANSCRIPT_CHARS:
        raise OverBound('held summary transcript exceeds its priced bound')


def finite_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def enabled(uid: str | None) -> bool:
    """Historical markers cannot authorize another charge after retirement."""
    return False


def candidate(row: dict) -> bool:
    """Nominate from existing metadata only. The claim is the sole admission authority."""
    if (
        row.get(FIELD) is not True
        or type(row.get('version')) is not int
        or row['version'] != 1
        or not row.get('uid')
        or not row.get('conversation_id')
        or any(row.get(key) for key in ('summary_seen', 'summary_repair', 'effects_only', 'age_gate_parked', 'dormant'))
    ):
        return False
    return enabled(row['uid'])
