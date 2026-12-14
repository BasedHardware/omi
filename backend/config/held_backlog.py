"""Budgeted first summaries for new paid legacy conversations from held speech.

The provider backlog gate releases speech the server held for days or weeks. On the legacy path each
released piece becomes a conversation with a stand-in title, and its enrichment row is parked by the
72 h age gate, so it never gets a summary and Home files it as noise. The experiment nominates a candidate. Only a budgeted claim may bypass the gate.

The marker is durable provenance on the enrichment outbox row, stamped by the projection that
created the conversation from a held result: the result took a backlog gate token
(``backlog_release``), or its transcript sat ready in merge for a day before it committed (a result
queued behind a held head). Appends into an existing conversation are never marked, so a
conversation the owner already saw summarized is not rewritten. v3 recording rows are skipped: they
are hidden and their builder writes the visible notes.
"""

import math
import os
import re
from typing import Any, TypeGuard

from config import reliability_experiments

FIELD = 'held_backlog_capture'
FLAG = reliability_experiments.HELD_BACKLOG_SUMMARIES_FLAG_KEY
# A ready transcript that waited this long for merge was held by the server, not late from the device.
MERGE_HELD_SECONDS = 24 * 3600


def worker_release_sha() -> str | None:
    """Bind the cost proof to the claiming worker's release stamp, even for jobs admitted on older builds."""
    sha = os.getenv('OMI_BACKEND_RELEASE_SHA', '')
    return sha if re.fullmatch('[a-f0-9]{40}', sha) else None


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
