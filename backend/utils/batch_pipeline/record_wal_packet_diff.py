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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import logging
import threading
import time
from typing import Any

from config.record_wal_storage import private_archive_bucket
from database import record_wal_sample as authority_reads
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.record_wal_handoff import HandoffConflict
from utils.batch_pipeline import record_wal_metrics as metrics
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.input_retention import artifact_missing
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE, Packet, index_live, overlap
from utils.batch_pipeline.record_wal_sample import (
    SampleReads,
    admitted_positions,
    read_opus_manifest_inventory,
    read_staged_packets,
    recheck_manifest_inventory,
)
from utils.batch_pipeline.source_audio import InvalidRetainedManifest
from utils.executors import run_blocking, sync_executor

logger = logging.getLogger(__name__)

# Not a verdict on these bytes: a retry can answer differently, so ``enforce`` does not
# memoize a miss that follows one of them.
RETRYABLE = frozenset({'skipped_busy', 'timed_out', 'check_failed'})
# The upload's answer waits for this: keep it short. Real conversations carry derived
# pcm16le objects alongside Opus packs (p99 total raw-live=156, max=247; p99 Opus=81,
# max=123), so caps cover production tails while bounding listing, manifest bytes,
# derived job manifests, total GCS objects, and wall time.
DEADLINE_SECONDS = 5.0
MAX_LISTED_OBJECTS = 512
MAX_PACKS = 128
MAX_DERIVED_JOBS = 128
MAX_MANIFEST_TOTAL = 48 * 1024 * 1024
MAX_SLICES = 4096
MAX_OBJECTS = 600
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


def _eligible_jobs(uid: str, cid: str, jobs) -> bool:
    """Cheap local preconditions before touching Firestore or staging storage."""
    if not isinstance(jobs, Sequence) or isinstance(jobs, (str, bytes)) or not jobs:
        return False
    if len(jobs) > MAX_DERIVED_JOBS:
        raise ArtifactReadLimit('WAL packet diff derived job count')
    for job in jobs:
        if (
            not isinstance(job, Mapping)
            or job.get('state') != 'committed'
            or job.get('owner_id') != uid
            or job.get('conversation_id') != cid
            or job.get('capture_source_conversation_id') not in {None, cid}
            or artifact_missing(dict(job))
            or job.get('live_receipt_overlap_samples')
            or not isinstance(job.get('audio_uri'), str)
            or not job['audio_uri'].startswith('gs://')
        ):
            return False
    return True


def _derive_slices(
    uid: str, cid: str, generation: int, row: Mapping, jobs, artifacts: Any, archive_bucket: str, budget
):
    """Derive admitted ``raw-live/`` slices at check time from committed jobs' OMIRECORD1 manifests.

    Equivalent in custody authority to ``wal_duplicate_source_v1`` (and stricter on
    ``state == 'committed'`` and ``live_receipt_overlap_samples`` exclusion): each
    committed job's ``audio_uri`` points to an immutable generation-pinned object
    encrypted with AES-GCM AAD binding owner, segment, conversation and privacy
    generation, holding the exact overlap-trimmed ``references`` table the worker read.
    """
    if (
        row.get('record_audio_closed') is not True
        or row.get('record_audio_partial')
        or row.get('record_upload_failed')
        or row.get('record_wal_handoff_present')
        or any(job.get('privacy_generation') != generation for job in jobs)
    ):
        return None
    store_artifacts: Any = artifacts() if callable(artifacts) else artifacts
    if store_artifacts is None:
        return None
    prefix = f'raw-live/{uid}/{cid}/'
    slices = []
    for job in jobs:
        item = WorkItem.from_dict(dict(job))
        try:
            refs = store_artifacts.load_record_references(item, read_budget=budget)
        except InvalidRetainedManifest:
            return None
        for ref in refs:
            budget.timeout(2)
            path = ref.get('path')
            if not isinstance(path, str) or len(path) > 512 or any(part in {'.', '..'} for part in path.split('/')):
                return None
            if ref.get('bucket') != archive_bucket or not path.startswith(prefix):
                continue
            ref_gen = ref.get('generation')
            first = ref.get('offset_frame')
            count = ref.get('frames')
            try:
                sample_rate = int(ref.get('sample_rate', 16000))
            except (TypeError, ValueError):
                return None
            if (
                type(ref_gen) is not int
                or ref_gen <= 0
                or type(first) is not int
                or first < 0
                or type(count) is not int
                or count <= 0
                or sample_rate != 16000
            ):
                return None
            if len(slices) >= MAX_SLICES:
                raise ArtifactReadLimit('WAL packet diff slice limit')
            slices.append(
                {
                    'unit': item.segment_id,
                    'path': path,
                    'generation': ref_gen,
                    'first': first,
                    'count': count,
                }
            )
    return slices or None


def verdict(
    paths,
    uid,
    cid,
    source,
    device,
    store,
    budget: ArtifactReadBudget,
    enforce=False,
    attestation=None,
    *,
    jobs=None,
    artifacts: Any = None,
    coalesced=False,
) -> PacketDiff:
    """Hash every uploaded packet and diff it against the record's admitted live slices. Never raises.

    Uses ``attestation['slices']`` when present. When absent in shadow mode (``enforce=False``),
    derives admitted slices at check time from committed record jobs' AAD-authenticated
    ``OMIRECORD1`` manifests; ``enforce=True`` strictly requires explicit intake attestation.
    Without an authoritative slice source (including overlap-masked or uncommitted jobs), fails
    closed with ``not_attested``.
    """
    slices = (attestation or {}).get('slices')
    has_attested = isinstance(slices, list) and bool(slices)
    if not has_attested:
        if enforce or coalesced:
            return PacketDiff('not_attested')
        try:
            if not _eligible_jobs(uid, cid, jobs):
                return PacketDiff('not_attested')
        except ArtifactReadLimit:
            return PacketDiff('timed_out' if time.monotonic() >= budget.deadline else 'over_limit')
    try:
        reads = SampleReads(budget)
        generation, row = authority_reads.authority(store, uid, cid, source, device, budget, reads)
        if not has_attested:
            slices = _derive_slices(uid, cid, generation, row, jobs, artifacts, private_archive_bucket(), budget)
            if not slices:
                return PacketDiff('not_attested')
        files = read_staged_packets(paths, budget, normalize_opus_names=True)
        versions: list = []
        read_opus_manifest_inventory(
            uid, cid, budget, versions=versions, max_listed=MAX_LISTED_OBJECTS, max_packs=MAX_PACKS
        )
        # Owner, consent and privacy must not have moved while the manifests were read.
        authority_reads.authority(store, uid, cid, source, device, budget, reads, expected_generation=generation)
        ordered = sorted(versions, key=lambda item: item[2][0].start)
        runs = [item[2] for item in ordered]
        result = diff(files, runs, budget.timeout, admitted_positions(slices, ordered, budget))
        if enforce and result.state == 'matched':
            # The answer releases the phone's copy: the live objects it relies on must be unchanged.
            recheck_manifest_inventory(versions, budget)
        return result
    except (BatchPrivacyBlocked, HandoffConflict, PermissionError):
        return PacketDiff('authority_refused')
    except ArtifactReadLimit:
        return PacketDiff('timed_out' if time.monotonic() >= budget.deadline else 'over_limit')
    except Exception as error:
        logger.info('event=record_wal_packet_diff outcome=check_failed exception_type=%s', type(error).__name__)
        return PacketDiff('check_failed')


async def evaluate(
    *,
    mode,
    uid,
    cid,
    source,
    device,
    paths,
    store,
    attestation=None,
    jobs=None,
    artifacts_factory=None,
    coalesced=False,
) -> str:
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
        elapsed = time.monotonic() - started
        metrics.packet_diff_seconds.inc(elapsed)
        metrics.packet_diff_fetch_bytes.inc(budget.received_bytes)
        metrics.packet_diff_duration_seconds.observe(elapsed)
        metrics.packet_diff_fetch_bytes_hist.observe(budget.received_bytes)

    has_attested = isinstance((attestation or {}).get('slices'), list) and bool((attestation or {}).get('slices'))
    if has_attested or mode == 'enforce':
        coro = run_blocking(
            sync_executor, verdict, paths, uid, cid, source, device, store, budget, mode == 'enforce', attestation
        )
    else:
        coro = run_blocking(
            sync_executor,
            verdict,
            paths,
            uid,
            cid,
            source,
            device,
            store,
            budget,
            mode == 'enforce',
            attestation,
            jobs=jobs,
            artifacts=artifacts_factory,
            coalesced=coalesced,
        )
    task = asyncio.ensure_future(coro)
    task.add_done_callback(finished)
    try:
        result = await asyncio.shield(task)
    except Exception:
        result = PacketDiff('check_failed')
    metrics.packet_diff.labels(mode, result.state).inc()
    metrics.packet_diff_audio_seconds.labels(mode, 'matched').inc(result.matched_seconds)
    metrics.packet_diff_audio_seconds.labels(mode, 'unmatched').inc(result.unmatched_seconds)
    logger.info(
        'event=record_wal_packet_diff mode=%s state=%s matched_seconds=%.1f unmatched_seconds=%.1f elapsed_ms=%d fetch_bytes=%d objects=%d',
        mode,
        result.state,
        result.matched_seconds,
        result.unmatched_seconds,
        round((time.monotonic() - started) * 1000),
        budget.received_bytes,
        budget.objects,
    )
    return result.state
