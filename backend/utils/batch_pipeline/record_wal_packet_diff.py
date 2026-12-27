"""Packet-hash diff: which uploaded WAL packets the live capture already holds (SCA-5807).

The phone writes each Opus packet to its WAL file and sends the same bytes live; the
live writer's custody manifest records a SHA-256, duration and size per packet. A
``matched`` verdict is identity, not similarity: every uploaded packet's (SHA-256,
duration, size) equals the live packet at one unique, strictly increasing, time-contiguous
position, placed either by an anchor of four distinct consecutive digests with a unique
live placement or by one step along the diagonal of an already placed neighbour. The packs
near the files are read first, and unique means unique in what was read. Nothing
is matched by timestamp, decode or likeness, so a non-unique anchor, a conflicting
placement, a manifest that fails its integrity checks or an exhausted budget leaves the
packet unmatched.

Read-only: it never writes and never raises. It runs before the decoded-PCM check,
because decoding removes the staged files this module hashes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
import functools
import logging
import math
import re
import threading
import time
from typing import Any

from config.audio_archive import derived_audio_bucket
from config.record_wal_duplicate import SOURCE_FIELD
from config.record_wal_storage import private_archive_bucket, raw_live_regional_bucket
from database import record_wal_sample as authority_reads
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.record_wal_handoff import HandoffConflict
from utils.batch_pipeline import record_wal_metrics as metrics
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.input_retention import artifact_missing
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE, Packet, index_live, overlap, tick
from utils.batch_pipeline.record_wal_duplicate import rollover_qualifier
from utils.batch_pipeline.record_wal_sample import (
    SampleReads,
    admitted_positions,
    read_opus_manifest_inventory,
    read_staged_packets,
    recheck_manifest_inventory,
    run_parallel_io,
)
from utils.batch_pipeline.source_audio import InvalidRetainedManifest
from utils.executors import run_blocking, start_background_task, storage_executor, sync_executor
from utils.other.audio_frame_table import FRAME_TABLE_REFUSALS, CaptureFrameOverlap

logger = logging.getLogger(__name__)

# Not a verdict on these bytes: a retry can answer differently, so ``enforce`` does not
# memoize a miss that follows one of them.
RETRYABLE = frozenset({'skipped_busy', 'timed_out', 'check_failed'})
# The upload's answer waits for this: keep it short. Real conversations carry derived
# pcm16le objects alongside Opus packs (p99 total raw-live=156, max=247; p99 Opus=81,
# max=123), so caps cover production tails while bounding listing, manifest bytes,
# derived job manifests, total GCS objects, and wall time.
DEADLINE_SECONDS = 5.0
# A long record can have more manifest bytes than fit in that time. Its files would run out of it at every try, so such
# a check starts once more with this time. It has a slot of its own, so that the short checks of others don't wait.
LONG_DEADLINE_SECONDS = 20.0
MAX_LISTED_OBJECTS = 512
MAX_PACKS = 128
MAX_DERIVED_JOBS = 128
MAX_MANIFEST_TOTAL = 48 * 1024 * 1024
MAX_SLICES = 4096
MAX_OBJECTS = 600
# A long record has more packs than fit in the time, and a file lies in two or three of them. Packs this close to the
# file are read first. If every packet is there, within this distance of its own time, the others are not read.
NEAR_TICKS = 10 * CLOCK_RATE
_slot = threading.BoundedSemaphore(1)
_long_slot = threading.BoundedSemaphore(1)
_SHADOW_TASKS: set[asyncio.Task[Any]] = set()

# Static allowlisted reasons for check_failed logs; never log raw exception strings or user data.
# The former single ``frame_table`` bucket mixed eight unrelated writer/reader violations
# under one label, so prod could not say which rule tripped. The names below stay static
# and carry no raw bytes or exception text, satisfying the same safety contract.
_CHECK_FAILED_REASONS = {
    **FRAME_TABLE_REFUSALS,
    'invalid packet proof': 'packet_proof',
    'invalid packet offset': 'packet_offset',
    'invalid frame duration': 'frame_duration',
    'PCM manifest byte length differs from sample count': 'pcm_byte_length',
    'manifest length changed': 'manifest_length',
    'manifest does not cover live object length': 'manifest_length',
    'manifest digest changed': 'manifest_binding',
    'manifest must be a JSON object': 'manifest_binding',
    'manifest does not bind live generation': 'manifest_binding',
    'manifest does not bind capture geometry': 'manifest_binding',
    'unsupported live capture geometry': 'manifest_binding',
    'conflicting live manifests': 'manifest_conflict',
    'regional raw-live inventory scope mismatch': 'regional_receipt',
    'regional raw-live object differs from its receipt': 'regional_receipt',
    'missing canonical WAL sample evidence': 'media_evidence',
    'capture pack owner mismatch': 'media_evidence',
    'live object metadata generation missing': 'media_evidence',
    'nonintegral live source coordinate': 'source_coord',
    'chunk_window slices require shadow mode': 'source_coord',
    'invalid chunk_window slice': 'source_coord',
    'unknown slice kind': 'source_coord',
}


def _check_failed_reason(error: BaseException) -> str:
    if isinstance(error, KeyError):
        return 'manifest_missing'
    if isinstance(error, ValueError):
        msg = error.args[0] if len(error.args) == 1 and type(error.args[0]) is str else ''
        return _CHECK_FAILED_REASONS.get(msg, 'other')
    return 'other'


@dataclass
class ShadowHandle:
    """Slot-holding handle carrying locally pre-read WAL packets until background launch or release."""

    files: list[tuple[str, int, list[Packet]]] | None = None
    early_state: str | None = None
    _released: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        _slot.release()


@dataclass(frozen=True)
class PacketDiff:
    state: str
    matched_seconds: float = 0.0
    unmatched_seconds: float = 0.0
    # File name -> ((first_packet_index, packet_count), ...) of packets the live capture lacks.
    unmatched_runs: dict[str, tuple[tuple[int, int], ...]] = field(default_factory=dict)
    only_processed_chunks: bool = False
    capture_start: float | None = field(default=None, compare=False)
    # Every packet was found close to its own time, so the other packs of the record were not read.
    near: bool = field(default=False, compare=False)
    # The first check ran out of time, and this is the answer of the one with more time.
    long: bool = field(default=False, compare=False)

    def receipt(self) -> dict[str, dict[str, float | None]]:
        """Ledger fields for a copy released by this match, so an audit can check its span. Empty for any other state."""
        if self.state != 'matched':
            return {}
        return {
            'packet_match': {
                'capture_start': self.capture_start,
                'file_seconds': round(self.matched_seconds + self.unmatched_seconds, 3),
                'matched_seconds': round(self.matched_seconds, 3),
            }
        }


@dataclass
class Evidence:
    """What a read-only caller learns besides the verdict. Asking for it also reads packs whose frame times overlap:
    packets still match only by hash, in order, and never across a break in the live times."""

    overlaps: list[str] = field(default_factory=list)
    # Hashes of stored packets the live server could not decode. They are not in ``runs``.
    empty: set[str] = field(default_factory=set)
    row: Mapping = field(default_factory=dict)
    files: Sequence[tuple[str, int, Sequence[Packet]]] = ()
    runs: Sequence[Sequence[Packet]] = ()
    admitted: set[tuple[int, int]] = field(default_factory=set)
    # File name -> uploaded packet index -> (run, packet) in ``runs``.
    placed: dict[str, dict[int, tuple[int, int]]] = field(default_factory=dict)


def _extend(
    wal: Sequence[Packet], runs: Sequence[Sequence[Packet]], anchored, check, *, repeats_only=False
) -> dict[int, tuple[int, int]]:
    """Place unanchored packets one step from a placed neighbour, on its own run and diagonal."""
    placed = dict(anchored)
    for step in (1, -1):
        for index in range(len(wal)) if step == 1 else range(len(wal) - 1, -1, -1):
            if index % 128 == 0:
                check(2)
            neighbour = placed.get(index - step)
            if index in placed or neighbour is None:
                continue
            if repeats_only and wal[index].identity != wal[index - step].identity:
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
    if repeats_only and len(placed) > len(anchored):
        # Keep overlap()'s two-millisecond bound over the whole expanded file.
        # A per-step tolerance alone allows small clock errors to accumulate.
        if len(placed) != len(wal):
            return {}
        offsets = [runs[r][p].start - wal[i].start for i, (r, p) in enumerate(ordered)]
        if max(offsets) - min(offsets) > 96:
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


def diff(
    files, runs: Sequence[Sequence[Packet]], check, admitted=None, *, qualify=None, reach=None, placements=None
) -> PacketDiff:
    """Compare staged ``(name, size, packets)`` files with live packet runs.

    With ``admitted`` (``(run, packet)`` indexes the record jobs admitted), a packet placed on a
    live packet outside it is unmatched: the live capture holds it but the record does not use it.
    So is, with ``reach``, a packet placed more than so many ticks from its own time.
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
        anchors = overlap(wal, runs, live_index, check)
        # Repeated Opus packets cannot each form a distinct four-packet anchor.
        # S1 still has to prove every position, including each exact repeat.
        placed = _extend(wal, runs, anchors, check, repeats_only=qualify is not None)
        if qualify is not None and not qualify(name, wal, placed):
            return PacketDiff('not_attested')
        if admitted is not None:
            placed = {index: where for index, where in placed.items() if where in admitted}
        if reach is not None:
            placed = {
                index: (run, position)
                for index, (run, position) in placed.items()
                if abs(runs[run][position].start - wal[index].start) <= reach
            }
        if claimed.intersection(placed.values()):
            placed = {}  # Two uploaded packets cannot both be one live packet.
        claimed.update(placed.values())
        if placements is not None:
            placements[name] = placed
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
    starts = [wal[0].start for _, _, wal in files if wal]
    return PacketDiff(
        state,
        matched / CLOCK_RATE,
        unmatched / CLOCK_RATE,
        holes,
        capture_start=min(starts) / CLOCK_RATE if starts else None,
    )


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


def _load_job_source_tables(
    jobs, store_artifacts: Any, budget: ArtifactReadBudget
) -> list[tuple[WorkItem, Any, list[dict[str, Any]]]] | None:
    items = [WorkItem.from_dict(dict(job)) for job in jobs]
    try:
        if len(items) == 1:
            capture_at, refs = store_artifacts.load_record_source_table(items[0], read_budget=budget)
            return [(items[0], capture_at, refs)]
        tables = run_parallel_io(
            [functools.partial(store_artifacts.load_record_source_table, item, read_budget=budget) for item in items],
            budget,
        )
    except InvalidRetainedManifest:
        return None
    return [(item, capture_at, refs) for item, (capture_at, refs) in zip(items, tables)]


def current_attestation(intake, row):
    """The intake's admitted-slice attestation, only while it describes this record revision and
    exactly these units (the duplicate ledger's own test); otherwise None."""
    attestation = intake.get(SOURCE_FIELD)
    if (
        not isinstance(attestation, dict)
        or intake.get('coalesce_group')
        or attestation.get('revision') != row.get('record_upload_revision')
        or intake.get('segment_ids') != attestation.get('units')
    ):
        return None
    return attestation


def _derive_slices(
    uid: str,
    cid: str,
    generation: int,
    row: Mapping,
    jobs,
    artifacts: Any,
    archive_bucket: str,
    budget,
    *,
    allow_chunk_windows: bool = True,
    proof=None,
):
    """Derive admitted slices at check time from committed jobs' AAD-authenticated OMIRECORD1 manifests.

    Equivalent in custody authority to ``wal_duplicate_source_v1`` for ``raw-live/`` slices
    (and stricter on ``state == 'committed'`` and ``live_receipt_overlap_samples`` exclusion).
    With ``allow_chunk_windows=True`` (the verdict() default for both shadow and enforce), also
    derives 48 kHz capture-time windows from ``chunks/`` refs using the AAD-authenticated
    ``capture_at``, ``start_frame``, and ``frames`` without reading any ``chunks/`` GCS objects:
    the admitted bytes are the same committed OMIRECORD1 manifests that admit ``raw-live/``
    refs, and ``91.8%`` of live prod intakes carry only ``chunks/`` refs. ``record_wal_duplicate``
    keeps ``allow_chunk_windows=False`` because its whole-bundle proof matches the per-packet
    offset table on ``raw-live/`` objects, not a capture-time window.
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
    loaded = _load_job_source_tables(jobs, store_artifacts, budget)
    if loaded is None:
        return None
    raw_prefix = f'raw-live/{uid}/{cid}/'
    chunk_prefix = f'chunks/{uid}/{cid}/'
    allowed_chunk_buckets = {name for name in (archive_bucket, derived_audio_bucket()) if name}
    saw_raw = saw_chunk = False
    valid_chunks = True
    raw_slices = []
    chunk_windows: list[tuple[int, int]] = []
    slice_count = 0
    for item, capture_at, refs in loaded:
        if not refs:
            valid_chunks = False
        if (
            isinstance(capture_at, bool)
            or not isinstance(capture_at, (int, float))
            or not math.isfinite(capture_at)
            or capture_at <= 0
        ):
            return None
        try:
            base_tick = tick(capture_at)
        except ValueError:
            return None
        for ref in refs:
            budget.timeout(2)
            path = ref.get('path')
            if not isinstance(path, str) or len(path) > 512 or any(part in {'.', '..'} for part in path.split('/')):
                return None
            raw_sr = ref.get('sample_rate', 16000)
            if isinstance(raw_sr, bool):
                return None
            try:
                sample_rate = int(raw_sr)
            except (TypeError, ValueError):
                return None
            if sample_rate != 16000:
                return None
            if path.startswith(raw_prefix):
                saw_raw = True
                bucket = ref.get('bucket')
                if not bucket or bucket not in {archive_bucket, raw_live_regional_bucket()}:
                    continue
                ref_gen = ref.get('generation')
                first = ref.get('offset_frame')
                count = ref.get('frames')
                if (
                    type(ref_gen) is not int
                    or ref_gen <= 0
                    or type(first) is not int
                    or first < 0
                    or type(count) is not int
                    or count <= 0
                ):
                    return None
                if slice_count >= MAX_SLICES:
                    raise ArtifactReadLimit('WAL packet diff slice limit')
                slice_count += 1
                raw_slices.append(
                    {
                        'unit': item.segment_id,
                        'path': path,
                        'generation': ref_gen,
                        'first': first,
                        'count': count,
                        **({} if bucket == archive_bucket else {'bucket': bucket}),
                    }
                )
            elif path.startswith(chunk_prefix):
                start_frame = ref.get('start_frame')
                frames = ref.get('frames')
                if (
                    ref.get('bucket') not in allowed_chunk_buckets
                    or type(start_frame) is not int
                    or start_frame < 0
                    or type(frames) is not int
                    or frames <= 0
                ):
                    if allow_chunk_windows:
                        return None
                    saw_chunk = True
                    valid_chunks = False
                    continue
                if not allow_chunk_windows:
                    saw_chunk = True
                    if (
                        type(ref.get('generation')) is not int
                        or ref['generation'] <= 0
                        or type(ref.get('offset_frame')) is not int
                        or ref['offset_frame'] < 0
                        or not math.isfinite(item.duration_seconds)
                        or start_frame + frames > round(item.duration_seconds * 16000)
                        or not isinstance(ref.get('pcm_sha256'), str)
                        or not re.fullmatch('[0-9a-f]{64}', ref['pcm_sha256'])
                    ):
                        valid_chunks = False
                    continue
                if slice_count >= MAX_SLICES:
                    raise ArtifactReadLimit('WAL packet diff slice limit')
                slice_count += 1
                chunk_windows.append((base_tick + start_frame * 3, base_tick + (start_frame + frames) * 3))
            else:
                return None
    if saw_chunk and not saw_raw:
        if proof is not None:
            proof.reason = 'chunks_only'
        # An empty list distinguishes a complete inspection with no original
        # references from a failed inspection (None). Neither proves coverage.
        return [] if valid_chunks else None
    merged_windows: list[tuple[int, int]] = []
    for lo, hi in sorted(chunk_windows):
        if merged_windows and lo <= merged_windows[-1][1] + 1:
            prev_lo, prev_hi = merged_windows[-1]
            merged_windows[-1] = (prev_lo, max(prev_hi, hi))
        else:
            merged_windows.append((lo, hi))
    slices = raw_slices + [{'kind': 'chunk_window', 'start_tick': lo, 'end_tick': hi} for lo, hi in merged_windows]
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
    files=None,
    source_claims=None,
    retained=None,
    allow_chunk_windows=True,
    original_only=False,
    recover_frame_overlap=False,
    proof=None,
    evidence: Evidence | None = None,
) -> PacketDiff:
    """Hash every uploaded packet and diff it against the record's admitted live slices. Never raises.

    Uses ``attestation['slices']`` when present. When absent, derives admitted slices at check
    time from committed record jobs' AAD-authenticated ``OMIRECORD1`` manifests; coalesced
    intakes still require explicit attestation because their source union is not reconstructable
    here. Both shadow and enforce derive the same ``raw-live/`` slices and 48 kHz
    ``chunk_window`` slices from the AAD-authenticated ``capture_at``/``start_frame``/``frames``
    on each ref — the same custody authority as an intake-time attestation and the only source
    admitted by ``91.8%`` of live prod intakes. Any uncommitted job, privacy-generation
    mismatch, overlap-masked job, coalesced intake, tampered/non-manifest staged blob, invalid
    chunk bounds/sample rate or chunk ref outside ``{private_archive_bucket, derived_audio_bucket}``
    fails closed as ``not_attested``, so audio the record trimmed, masked or never admitted is
    never released.
    """
    slices = (attestation or {}).get('slices')
    has_attested = isinstance(slices, list) and bool(slices)
    # Rollover must prove exact raw offsets from the committed jobs even if the intake
    # carries an attestation. A stale or contradictory table cannot broaden coverage.
    derive = not has_attested or not allow_chunk_windows
    if derive:
        if coalesced:
            return PacketDiff('not_attested')
        try:
            if not _eligible_jobs(uid, cid, jobs):
                if proof is not None:
                    proof.reason = 'ineligible_jobs'
                return PacketDiff('not_attested')
        except ArtifactReadLimit:
            return PacketDiff('timed_out' if time.monotonic() >= budget.deadline else 'over_limit')
    try:
        reads = SampleReads(budget)
        generation, row = authority_reads.authority(store, uid, cid, source, device, budget, reads)
        if derive:
            derived = _derive_slices(
                uid,
                cid,
                generation,
                row,
                jobs,
                artifacts,
                private_archive_bucket(),
                budget,
                allow_chunk_windows=allow_chunk_windows,
                proof=proof,
            )
            if not derived:
                if proof is not None and proof.reason is None:
                    proof.reason = 'missing_raw_slices'
                return PacketDiff('not_attested', only_processed_chunks=derived == [] and not has_attested)
            if original_only:
                # Only a chunks-only manifest qualifies. Do not load or compare raw archives.
                return PacketDiff('not_attested')
            if has_attested and derived != slices:
                if proof is not None:
                    proof.reason = 'attestation_mismatch'
                return PacketDiff('not_attested')
            slices = derived
        if files is None:
            files = read_staged_packets(paths, budget, normalize_opus_names=True)
        versions: list = []

        def live():
            ordered = sorted(versions, key=lambda item: item[2][0].start)
            return (
                ordered,
                [item[2] for item in ordered],
                admitted_positions(slices, ordered, budget, allow_chunk_windows=allow_chunk_windows),
            )

        def near(start, end):
            return any(
                start - NEAR_TICKS < wal[-1].start + wal[-1].ticks and wal[0].start < end + NEAR_TICKS
                for _, _, wal in files
                if wal
            )

        result, ordered = None, []

        def found_near():
            nonlocal result
            _, runs, admitted = live()
            found = diff(files, runs, budget.timeout, admitted, reach=NEAR_TICKS)
            result = replace(found, near=True) if found.state == 'matched' else None
            return result is not None

        # The older-original proofs look at the whole record, so they read all of it. So does a caller that counts what
        # the record lacks: there, not found must never mean not read.
        older_proof = source_claims is not None or retained is not None
        every_pack = older_proof or evidence is not None
        read_opus_manifest_inventory(
            uid,
            cid,
            budget,
            versions=versions,
            max_listed=MAX_LISTED_OBJECTS,
            max_packs=MAX_PACKS,
            strict_s1=older_proof,
            first=None if every_pack else (near, found_near),
            evidence=evidence,
        )
        # Owner, consent and privacy must not have moved while the manifests were read.
        authority_reads.authority(store, uid, cid, source, device, budget, reads, expected_generation=generation)
        if result is None:
            ordered, runs, admitted = live()
            qualify = None
            if retained is not None:
                if not retained.disjoint(slices, ordered):
                    return PacketDiff('not_attested')
                qualify = retained.qualifier(source_claims, runs, admitted, ordered, budget)
            elif source_claims is not None:
                qualify = rollover_qualifier(source_claims, runs, admitted, ordered, budget, proof=proof)
            placements = None
            if evidence is not None:
                evidence.row, evidence.files, evidence.runs, evidence.admitted = row, files, runs, admitted
                placements = evidence.placed
            result = diff(files, runs, budget.timeout, admitted, qualify=qualify, placements=placements)
        if enforce and result.state == 'matched':
            # The answer releases the phone's copy: the live objects it relies on must be unchanged.
            if retained is not None and not retained.verify(ordered, budget):
                return PacketDiff('not_attested')
            recheck_manifest_inventory(versions, budget)
        return result
    except (BatchPrivacyBlocked, HandoffConflict, PermissionError):
        return PacketDiff('authority_refused')
    except ArtifactReadLimit:
        return PacketDiff('timed_out' if time.monotonic() >= budget.deadline else 'over_limit')
    except Exception as error:
        # Only strict uploads have PCM and bounded exact-file recovery after a failed proof.
        state = 'frame_overlap' if recover_frame_overlap and isinstance(error, CaptureFrameOverlap) else 'check_failed'
        if state == 'check_failed' and time.monotonic() >= budget.deadline:
            state = 'timed_out'  # A read that the limit cut off raises the error of its own library.
        logger.info(
            'event=record_wal_packet_diff outcome=%s exception_type=%s reason=%s',
            state,
            type(error).__name__,
            _check_failed_reason(error),
        )
        return PacketDiff(state)


def _read_local_files(paths) -> list[tuple[str, int, list[Packet]]]:
    local_budget = ArtifactReadBudget(time.monotonic() + DEADLINE_SECONDS, MAX_MANIFEST_TOTAL, MAX_OBJECTS)
    return read_staged_packets(paths, local_budget, normalize_opus_names=True)


def _record_outcome(
    mode: str, result: PacketDiff, elapsed: float, budget: ArtifactReadBudget, covered: bool | None
) -> None:
    metrics.packet_diff_seconds.inc(elapsed)
    metrics.packet_diff_fetch_bytes.inc(budget.received_bytes)
    metrics.packet_diff_duration_seconds.observe(elapsed)
    metrics.packet_diff_fetch_bytes_hist.observe(budget.received_bytes)
    metrics.packet_diff.labels(mode, result.state).inc()
    if covered is not None:
        metrics.packet_diff_pcm.labels(result.state, 'covered' if covered else 'miss').inc()
    metrics.packet_diff_audio_seconds.labels(mode, 'matched').inc(result.matched_seconds)
    metrics.packet_diff_audio_seconds.labels(mode, 'unmatched').inc(result.unmatched_seconds)
    logger.info(
        'event=record_wal_packet_diff mode=%s state=%s matched_seconds=%.1f unmatched_seconds=%.1f elapsed_ms=%d fetch_bytes=%d objects=%d near=%s',
        mode,
        result.state,
        result.matched_seconds,
        result.unmatched_seconds,
        round(elapsed * 1000),
        budget.received_bytes,
        budget.objects,
        result.near,
    )


async def prepare_shadow(paths) -> ShadowHandle | None:
    """Acquire the single shadow slot and read ONLY local staged WAL packets before decode deletes them."""
    if not _slot.acquire(blocking=False):
        metrics.packet_diff.labels('shadow', 'skipped_busy').inc()
        return None
    handle = ShadowHandle()
    try:
        files = await run_blocking(storage_executor, _read_local_files, paths)
    except ArtifactReadLimit:
        handle.release()
        metrics.packet_diff.labels('shadow', 'over_limit').inc()
        return ShadowHandle(early_state='over_limit', _released=True)
    except BaseException as error:
        handle.release()
        if isinstance(error, Exception):
            logger.info(
                'event=record_wal_packet_diff outcome=check_failed exception_type=%s reason=%s',
                type(error).__name__,
                _check_failed_reason(error),
            )
            metrics.packet_diff.labels('shadow', 'check_failed').inc()
            return ShadowHandle(early_state='check_failed', _released=True)
        raise
    if not files or not any(wal for _, _, wal in files):
        handle.release()
        metrics.packet_diff.labels('shadow', 'unsupported').inc()
        return ShadowHandle(early_state='unsupported', _released=True)
    handle.files = files
    return handle


def launch_shadow(
    handle: ShadowHandle,
    *,
    covered: bool,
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
) -> None:
    """Run shadow Firestore + parallel GCS packet diff detached on ``storage_executor``."""
    if handle.early_state is not None:
        handle.release()
        metrics.packet_diff_pcm.labels(handle.early_state, 'covered' if covered else 'miss').inc()
        return

    handed_off = False

    async def _run_shadow() -> None:
        nonlocal handed_off
        started = time.monotonic()
        budget = ArtifactReadBudget(started + DEADLINE_SECONDS, MAX_MANIFEST_TOTAL, MAX_OBJECTS)
        files = handle.files
        inner = asyncio.ensure_future(
            run_blocking(
                storage_executor,
                verdict,
                paths,
                uid,
                cid,
                source,
                device,
                store,
                budget,
                False,
                attestation,
                jobs=jobs,
                artifacts=artifacts_factory,
                coalesced=coalesced,
                files=files,
            )
        )
        inner.add_done_callback(lambda _fut: handle.release())
        handed_off = True
        try:
            result = await asyncio.shield(inner)
        except Exception as error:
            logger.info(
                'event=record_wal_packet_diff outcome=check_failed exception_type=%s reason=%s',
                type(error).__name__,
                _check_failed_reason(error),
            )
            result = PacketDiff('check_failed')
        finally:
            handle.files = None
        _record_outcome('shadow', result, time.monotonic() - started, budget, covered)

    try:
        task = start_background_task(_run_shadow(), name='record_wal_packet_diff_shadow')
    except BaseException:
        handle.release()
        raise

    def _on_shadow_task_done(done_task: asyncio.Task[Any]) -> None:
        _SHADOW_TASKS.discard(done_task)
        if not handed_off:
            handle.release()

    _SHADOW_TASKS.add(task)
    task.add_done_callback(_on_shadow_task_done)


async def drain_shadow_tasks(timeout: float = 5.0) -> None:
    """Await any active detached shadow tasks (used by unit tests)."""
    tasks = list(_SHADOW_TASKS)
    if tasks:
        await asyncio.wait(tasks, timeout=timeout)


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
) -> PacketDiff:
    """Count one verdict for ``mode`` (shadow or enforce) and return it. Never raises."""

    def check(budget):
        result = verdict(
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
            recover_frame_overlap=mode == 'enforce',
        )
        return result, None

    result, _ = await bounded_check(mode, check)
    if mode == 'enforce' and result.state == 'timed_out':
        result, _ = await bounded_check(mode, check, long=True)
        result = replace(result, long=True)
    return result


async def bounded_check(mode, check, *, long=False):
    """Share one slot and deadline across packet proof and any enclosing replay checks."""
    slot, seconds = (_long_slot, LONG_DEADLINE_SECONDS) if long else (_slot, DEADLINE_SECONDS)
    if not slot.acquire(blocking=False):
        metrics.packet_diff.labels(mode, 'skipped_busy').inc()
        return PacketDiff('skipped_busy'), None
    started = time.monotonic()
    budget = ArtifactReadBudget(started + seconds, MAX_MANIFEST_TOTAL, MAX_OBJECTS)

    def finished(_task):
        # Only when the blocking read has really ended, so a cancelled request cannot
        # free the slot while its thread still runs.
        slot.release()
        elapsed = time.monotonic() - started
        metrics.packet_diff_seconds.inc(elapsed)
        metrics.packet_diff_fetch_bytes.inc(budget.received_bytes)
        metrics.packet_diff_duration_seconds.observe(elapsed)
        metrics.packet_diff_fetch_bytes_hist.observe(budget.received_bytes)

    task = asyncio.ensure_future(run_blocking(sync_executor, check, budget))
    task.add_done_callback(finished)
    try:
        result, reply = await asyncio.shield(task)
    except Exception:
        result, reply = PacketDiff('check_failed'), None
    metrics.packet_diff.labels(mode, result.state).inc()
    metrics.packet_diff_audio_seconds.labels(mode, 'matched').inc(result.matched_seconds)
    metrics.packet_diff_audio_seconds.labels(mode, 'unmatched').inc(result.unmatched_seconds)
    logger.info(
        'event=record_wal_packet_diff mode=%s state=%s matched_seconds=%.1f unmatched_seconds=%.1f elapsed_ms=%d fetch_bytes=%d objects=%d near=%s limit_s=%d',
        mode,
        result.state,
        result.matched_seconds,
        result.unmatched_seconds,
        round((time.monotonic() - started) * 1000),
        budget.received_bytes,
        budget.objects,
        result.near,
        seconds,
    )
    return result, reply
