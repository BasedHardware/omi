"""Read-only comparison of staged Opus WALs with raw-live packet custody."""

import asyncio
import threading
import time

from prometheus_client import Counter

from database import record_wal_sample as state
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.record_wal_handoff import HandoffConflict
from utils.batch_pipeline import record_wal_sample as sample
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_wal_alignment import index_live, packet_diff
from utils.executors import db_executor, run_blocking, storage_executor
from utils.other.raw_audio import WAL_FORMAT

ATTEMPT_SECONDS = 5
_slot = threading.Lock()
verdicts = Counter(
    'omi_record_wal_packet_diff_verdict_total',
    'Packet custody verdicts for fresh record WAL coverage checks',
    ['mode', 'verdict'],
)
for _verdict in ('matched', 'unmatched', 'busy', 'limit', 'authority_refused', 'unavailable'):
    verdicts.labels('shadow', _verdict)


def supports(paths):
    for path in paths:
        info = sample.staged_provenance(path, normalize_names=True)
        if info.get('format') != WAL_FORMAT or info.get('channels') != 1:
            return False
    return bool(paths)


def _compare(uid, cid, paths, budget, enforce):
    files = sample.read_staged_packets(paths, budget, normalize_opus_names=True)
    if any(not packets for _, _, packets in files):
        return False
    versions = []
    runs, _ = sample.read_manifest_inventory(uid, cid, False, budget, versions=versions)
    # Order packs by capture position. Interleaved packs supply no single
    # live packet order. A gap is allowed but cannot seed or extend an anchor.
    for left, right in zip(runs, runs[1:]):
        if left[-1].start + left[-1].ticks - right[0].start > 96:
            return False
    live = [packet for run in runs for packet in run]
    placements = index_live([live], budget.timeout)
    used = set()
    for _, _, wal in files:
        missing, matches = packet_diff(wal, live, placements, budget.timeout)
        if missing or not used.isdisjoint(matches.values()):
            return False
        used.update(matches.values())
    if enforce:
        sample.recheck_manifest_inventory(versions, budget)
    return True


async def _evaluate(store, uid, cid, source, device, paths, mode, budget):
    try:
        reads = sample.SampleReads(budget)
        generation, _ = await run_blocking(db_executor, state.authority, store, uid, cid, source, device, budget, reads)
        if not await run_blocking(storage_executor, _compare, uid, cid, paths, budget, mode == 'enforce'):
            return 'unmatched', None
        # Bind the result to current consent and ownership. Enforcement pins
        # this privacy generation again when it commits the existing alias.
        await run_blocking(
            db_executor, state.authority, store, uid, cid, source, device, budget, reads, expected_generation=generation
        )
        budget.timeout(1)
        return 'matched', generation
    except (BatchPrivacyBlocked, HandoffConflict):
        return 'authority_refused', None
    except (ArtifactReadLimit, TimeoutError):
        return 'limit', None
    except Exception:
        return 'unavailable', None
    finally:
        _slot.release()


async def evaluate(store, uid, cid, source, device, paths, mode):
    if not _slot.acquire(blocking=False):
        verdicts.labels(mode, 'busy').inc()
        return 'busy', None
    budget = ArtifactReadBudget(time.monotonic() + ATTEMPT_SECONDS, sample.MAX_MANIFEST_TOTAL, 2 + 3 * sample.MAX_PACKS)
    # Shield the attempt so a deadline or request cancellation cannot release
    # the slot while a blocking inventory call is still running.
    task = asyncio.create_task(_evaluate(store, uid, cid, source, device, paths, mode, budget))
    try:
        async with asyncio.timeout(ATTEMPT_SECONDS):
            verdict, generation = await asyncio.shield(task)
    except TimeoutError:
        verdict, generation = 'limit', None
    verdicts.labels(mode, verdict).inc()
    return verdict, generation
