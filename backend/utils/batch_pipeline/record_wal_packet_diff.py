"""Packet-hash diff: which uploaded WAL packets the live capture already holds (SCA-5807).

The phone writes each Opus packet to its WAL file and sends the same bytes live; the
live writer's custody manifest records a SHA-256, duration and size per packet. A
``matched`` verdict is identity, not similarity: every uploaded packet's (SHA-256,
duration, size) equals the live packet at one unique, strictly increasing, time-contiguous
position, placed either by an anchor of four distinct consecutive digests with a unique
live placement or by one step along the diagonal of an already placed neighbour. Nothing
is matched by timestamp, decode or likeness, so a non-unique anchor, a conflicting
placement, a manifest that fails its integrity checks or an exhausted budget leaves the
packet unmatched.

Read-only: it never writes and never raises. It runs before the decoded-PCM check,
because decoding removes the staged files this module hashes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
import logging
import threading
import time

from database import record_wal_sample as authority_reads
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.record_wal_handoff import HandoffConflict
from utils.batch_pipeline import record_wal_metrics as metrics
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE, Packet, index_live, overlap
from utils.batch_pipeline.record_wal_sample import (
    MAX_MANIFEST_TOTAL,
    MAX_PACKS,
    SampleReads,
    admitted_positions,
    read_manifest_inventory,
    read_staged_packets,
    recheck_manifest_inventory,
)
from utils.executors import run_blocking, sync_executor

logger = logging.getLogger(__name__)

# Not a verdict on these bytes: a retry can answer differently, so ``enforce`` does not
# memoize a miss that follows one of them.
RETRYABLE = frozenset({'skipped_busy', 'timed_out', 'check_failed'})
# The upload's answer waits for this: keep it short. Two listings and at most MAX_PACKS
# manifests, plus the enforce recheck of each pack's two objects, fit the object cap; the
# byte cap is the manifest reader's own.
DEADLINE_SECONDS = 5.0
MAX_OBJECTS = 2 + 3 * MAX_PACKS
_slot = threading.BoundedSemaphore(1)


@dataclass(frozen=True)
class PacketDiff:
    state: str
    matched_seconds: float = 0.0
    unmatched_seconds: float = 0.0
    # File name -> ((first_packet_index, packet_count), ...) of packets the live capture lacks.
    unmatched_runs: dict[str, tuple[tuple[int, int], ...]] = field(default_factory=dict)


def _extend(wal: Sequence[Packet], runs: Sequence[Sequence[Packet]], anchored, check) -> dict[int, tuple[int, int]]:
    """Place unanchored packets one step from a placed neighbour, on its own run and diagonal."""
    placed = dict(anchored)
    for step in (1, -1):
        for index in range(len(wal)) if step == 1 else range(len(wal) - 1, -1, -1):
            if index % 128 == 0:
                check(2)
            neighbour = placed.get(index - step)
            if index in placed or neighbour is None:
                continue
            run, position = neighbour[0], neighbour[1] + step
            live = runs[run]
            if not 0 <= position < len(live) or live[position].identity != wal[index].identity:
                continue
            earlier, later = live[min(position, position - step)], live[max(position, position - step)]
            if abs(earlier.start + earlier.ticks - later.start) > 96:
                continue  # A live time gap is not a diagonal step.
            placed[index] = (run, position)
    ordered = [placed[index] for index in sorted(placed)]
    if any(left >= right for left, right in zip(ordered, ordered[1:])):
        return {}
    return placed


def _holes(count: int, placed) -> tuple[tuple[int, int], ...]:
    holes: list[tuple[int, int]] = []
    for index in range(count):
        if index in placed:
            continue
        if holes and holes[-1][0] + holes[-1][1] == index:
            holes[-1] = (holes[-1][0], holes[-1][1] + 1)
        else:
            holes.append((index, 1))
    return tuple(holes)


def diff(files, runs: Sequence[Sequence[Packet]], check, admitted=None) -> PacketDiff:
    """Compare staged ``(name, size, packets)`` files with live packet runs.

    With ``admitted`` (``(run, packet)`` indexes the record jobs admitted), a packet placed on a
    live packet outside it is unmatched: the live capture holds it but the record does not use it.
    """
    if not runs:
        return PacketDiff('no_live_packets')
    live_index = index_live(runs, check, include_cross_run_ambiguity=True)
    claimed: set[tuple[int, int]] = set()
    matched = unmatched = 0
    holes: dict[str, tuple[tuple[int, int], ...]] = {}
    unsupported = False
    for name, _, wal in files:
        if not wal:
            unsupported = True
            continue
        placed = _extend(wal, runs, overlap(wal, runs, live_index, check), check)
        if admitted is not None:
            placed = {index: where for index, where in placed.items() if where in admitted}
        if claimed.intersection(placed.values()):
            placed = {}  # Two uploaded packets cannot both be one live packet.
        claimed.update(placed.values())
        matched += sum(wal[index].ticks for index in placed)
        unmatched += sum(packet.ticks for index, packet in enumerate(wal) if index not in placed)
        if len(placed) != len(wal):
            holes[name] = _holes(len(wal), placed)
    if unsupported:
        state = 'unsupported'
    elif not holes:
        state = 'matched'
    else:
        state = 'unmatched' if not matched else 'partial'
    return PacketDiff(state, matched / CLOCK_RATE, unmatched / CLOCK_RATE, holes)


def verdict(
    paths, uid, cid, source, device, store, budget: ArtifactReadBudget, enforce=False, attestation=None
) -> PacketDiff:
    """Hash every uploaded packet and diff it against the record's admitted live slices. Never raises.

    ``attestation`` is the record intake's source attestation. Without it there is no proof of which
    live packets the record jobs use (overlap trimming drops some), so nothing can be matched.
    """
    slices = (attestation or {}).get('slices')
    if not isinstance(slices, list) or not slices:
        return PacketDiff('not_attested')
    try:
        reads = SampleReads(budget)
        generation, _ = authority_reads.authority(store, uid, cid, source, device, budget, reads)
        files = read_staged_packets(paths, budget, normalize_opus_names=True)
        versions: list = []
        runs, _ = read_manifest_inventory(uid, cid, False, budget, versions=versions)
        # Owner, consent and privacy must not have moved while the manifests were read.
        authority_reads.authority(store, uid, cid, source, device, budget, reads, expected_generation=generation)
        ordered = sorted(versions, key=lambda item: item[2][0].start)
        result = diff(files, runs, budget.timeout, admitted_positions(slices, ordered, budget))
        if enforce and result.state == 'matched':
            # The answer releases the phone's copy: the live objects it relies on must be unchanged.
            recheck_manifest_inventory(versions, budget)
        return result
    except (BatchPrivacyBlocked, HandoffConflict):
        return PacketDiff('authority_refused')
    except ArtifactReadLimit:
        return PacketDiff('timed_out' if time.monotonic() >= budget.deadline else 'over_limit')
    except Exception as error:
        logger.info('event=record_wal_packet_diff outcome=check_failed exception_type=%s', type(error).__name__)
        return PacketDiff('check_failed')


async def evaluate(*, mode, uid, cid, source, device, paths, store, attestation=None) -> str:
    """Count one verdict for ``mode`` (shadow or enforce) and return its state. Never raises."""
    if not _slot.acquire(blocking=False):
        metrics.packet_diff.labels(mode, 'skipped_busy').inc()
        return 'skipped_busy'
    started = time.monotonic()
    budget = ArtifactReadBudget(started + DEADLINE_SECONDS, MAX_MANIFEST_TOTAL, MAX_OBJECTS)

    def finished(_task):
        # Only when the blocking read has really ended, so a cancelled request cannot
        # free the slot while its thread still runs.
        _slot.release()
        metrics.packet_diff_seconds.inc(time.monotonic() - started)
        metrics.packet_diff_fetch_bytes.inc(budget.received_bytes)

    task = asyncio.ensure_future(
        run_blocking(
            sync_executor, verdict, paths, uid, cid, source, device, store, budget, mode == 'enforce', attestation
        )
    )
    task.add_done_callback(finished)
    try:
        result = await asyncio.shield(task)
    except Exception:
        result = PacketDiff('check_failed')
    metrics.packet_diff.labels(mode, result.state).inc()
    metrics.packet_diff_audio_seconds.labels(mode, 'matched').inc(result.matched_seconds)
    metrics.packet_diff_audio_seconds.labels(mode, 'unmatched').inc(result.unmatched_seconds)
    logger.info(
        'event=record_wal_packet_diff mode=%s state=%s matched_seconds=%.1f unmatched_seconds=%.1f',
        mode,
        result.state,
        result.matched_seconds,
        result.unmatched_seconds,
    )
    return result.state
