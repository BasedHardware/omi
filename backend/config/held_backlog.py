"""Budgeted first summaries for new paid legacy conversations from held speech.

The provider backlog gate releases speech the server held for days or weeks. On the legacy path each
released piece becomes a conversation with a stand-in title, and its enrichment row is parked by the
72 h age gate, so it never gets a summary and Home files it as noise. The experiment nominates a
candidate. Only a claim that commits a prepaid charge may bypass the gate, and that lease buys one
bounded, first-party, summary-only attempt (``ProcessingTrigger.HELD_BACKLOG_SUMMARY``).

The marker is durable provenance on the enrichment outbox row, stamped by the projection that
created the conversation from a held result: the result took a backlog gate token
(``backlog_release``), or its transcript sat ready in merge for a day before it committed (a result
queued behind a held head). Appends into an existing conversation are never marked, so a
conversation the owner already saw summarized is not rewritten. v3 recording rows are skipped: they
are hidden and their builder writes the visible notes.
"""

import math
from typing import Any, TypeGuard

from config import reliability_experiments

FIELD = 'held_backlog_capture'
FLAG = reliability_experiments.HELD_BACKLOG_SUMMARIES_FLAG_KEY
# A ready transcript that waited this long for merge was held by the server, not late from the device.
MERGE_HELD_SECONDS = 24 * 3600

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


def held(entry: dict, job: dict) -> bool:
    """A committed late result the backlog hold kept: a gate token, or a day ready behind the merge head."""
    if entry.get('late_capture') is not True:
        return False
    if entry.get('backlog_release') is True:
        return True
    ready, committed = job.get('ready_at'), entry.get('committed_at')
    return (
        job.get('fresh_capture') is not True
        and finite_number(ready)
        and finite_number(committed)
        and committed - ready >= MERGE_HELD_SECONDS
    )


def created_by(receipt: dict, conversation_id: str) -> bool:
    """The projection receipt created this output conversation (an append never counts)."""
    outputs = receipt.get('size_rollover_outputs')
    if outputs:
        return any(
            output.get('conversation_id') == conversation_id and output.get('created') is True for output in outputs
        )
    return receipt.get('conversation_id') == conversation_id and receipt.get('created') is True


def enabled(uid: str | None) -> bool:
    return bool(uid) and reliability_experiments.enabled(FLAG, uid)


def mark(payload: dict, receipt: dict, session: Any, binding: Any) -> dict:
    """The projection's enrichment payload, with the marker when it created this conversation from a held result."""
    if (
        created_by(receipt, payload['conversation_id'])
        and held(session.entry, session.job)
        and enabled(binding.owner_id)
    ):
        return {**payload, FIELD: True}
    return payload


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
