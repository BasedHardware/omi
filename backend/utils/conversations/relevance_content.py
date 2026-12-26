"""Owner speech evidence and the shared derived-consumer gate. Duration never discards."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from models.speaker_evidence import OWNER, SpeakerEvidence
from utils.conversations.admission import blocks_personal_extraction


def value(row: Any, name: str, default: Any = None) -> Any:
    return row.get(name, default) if isinstance(row, Mapping) else getattr(row, name, default)


def owner_speech_seconds(evidence: SpeakerEvidence | None, segments: Sequence[Any]) -> float | None:
    """Consume producer bands, without re-thresholding probability or legacy is_user.

    Missing/partial/stale evidence is unknown, never evidence of owner absence.
    A plausible acoustic owner protects its whole cluster against exclusion,
    without granting owner attribution. Manual decisions protect only their
    explicitly bound segments.
    """
    if evidence is None or evidence.status != 'resolved' or not evidence.clusters:
        return None
    ids = {str(value(s, 'id')) for s in segments if value(s, 'id')}
    covered = {sid for cluster in evidence.clusters for sid in cluster.segment_ids}
    if not ids or len(ids) != len(segments) or ids != covered:
        return None
    seconds = 0.0
    for cluster in evidence.clusters:
        if not math.isfinite(cluster.speech_seconds) or cluster.speech_seconds < 0:
            return None
        owners = [
            c
            for c in cluster.candidates
            if c.person_id == OWNER and c.band in ('confident', 'likely') and c.source != 'roster'
        ]
        if any(c.source != 'manual' for c in owners):
            seconds += cluster.speech_seconds
        elif owners:
            # A one-second manual excerpt cannot turn twenty minutes of a
            # bystander's voice into owner speech. Older unscoped evidence is
            # unknown and therefore conservatively abstains from exclusion.
            if any(c.segment_ids is None for c in owners):
                return None
            manual_ids = {sid for c in owners for sid in c.segment_ids or ()}
            if not manual_ids or not manual_ids.issubset(cluster.segment_ids):
                return None
            for segment in segments:
                if str(value(segment, 'id')) not in manual_ids:
                    continue
                start, end = value(segment, 'start'), value(segment, 'end')
                if (
                    not isinstance(start, (int, float))
                    or not isinstance(end, (int, float))
                    or not math.isfinite(start)
                    or not math.isfinite(end)
                    or end < start
                ):
                    return None
                seconds += end - start
    return seconds


def exclude_from_derived(uid: str, conversation: Any, *, consumer: str) -> bool:
    """One check per consumer: the pre-pairing quarantine, and for every consumer but notes the R-20261026-02
    life-graph gate and, for memories and action items, the zero-owner guard (``utils.conversations.admission``)."""
    if is_pre_pairing_quarantined(conversation):
        return True
    return consumer != 'notes' and blocks_personal_extraction(conversation, consumer)
