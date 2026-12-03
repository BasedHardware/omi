"""Aggregate bytes in this instance's local ``syncing/`` stage, for the backend-sync trial.

``_retrieve_file_paths_v2`` writes every upload body under ``syncing/{uid}/{job_id}/``
on the instance that admitted it and removes a failed request's whole subtree. The
trial guard needs that per-instance stock as ``aggregate staging bytes``: large values
mean upload bodies (or their leftovers) are piling up inside the container.

One sampler per instance. The walk is the only producer, and it runs only in the
process holding the instance maintenance lease, so a two-worker instance never counts
the same tree twice. Values are exposed through the ordinary ``/metrics`` scrape (the
worker-group collector merges and picks the leader's gauge first), so a replaced
worker that still holds staged bytes cannot add a second sample.

No content, uid, job id or path label is published: the only output is whole-tree byte
and file totals plus the walk's own age and completeness. A tree that does not exist
is a real zero; an instance that has not completed a walk yet has no byte series at
all, which a reader must keep distinct from zero.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from prometheus_client import CollectorRegistry, REGISTRY
from prometheus_client.metrics_core import GaugeMetricFamily
from prometheus_client.registry import Collector

PREFIX = 'omi_sync_staging_'

# Bounded so a pathological tree cannot hold a scrape: 200k entries and 5 seconds is
# far above an ordinary instance stage (jobs are per-utterance and cleaned on success).
DEFAULT_SAMPLE_INTERVAL_SECONDS = 60.0
DEFAULT_MAX_ENTRIES = 200_000
DEFAULT_MAX_SCAN_SECONDS = 5.0


@dataclass(frozen=True)
class StagingSample:
    """One completed walk. ``complete`` is false when a bound cut it short."""

    bytes: int
    files: int
    complete: bool
    seconds: float
    completed_at: float


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, ''))
    except ValueError:
        return default
    return value if value > 0 else default


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ''))
    except ValueError:
        return default
    return value if value > 0 else default


def sample_interval_seconds() -> float:
    return _env_float('OMI_SYNC_STAGING_SAMPLE_SECONDS', DEFAULT_SAMPLE_INTERVAL_SECONDS)


def max_entries() -> int:
    return _env_int('OMI_SYNC_STAGING_MAX_ENTRIES', DEFAULT_MAX_ENTRIES)


def max_scan_seconds() -> float:
    return _env_float('OMI_SYNC_STAGING_MAX_SCAN_SECONDS', DEFAULT_MAX_SCAN_SECONDS)


def measure(
    root: Path,
    *,
    entry_limit: int,
    time_limit: float,
    clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], float] = time.time,
) -> StagingSample:
    """Sum regular-file bytes under ``root`` within both bounds; never follow symlinks.

    A directory that cannot be listed marks the walk incomplete but keeps the bytes of
    the subtrees that could be read. A missing root is a complete, empty tree.
    """
    started = clock()
    total = files = visited = 0
    complete = True
    directories = [root]
    while directories:
        if visited >= entry_limit or clock() - started > time_limit:
            complete = False
            break
        directory = directories.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    visited += 1
                    if visited > entry_limit or clock() - started > time_limit:
                        complete = False
                        break
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            directories.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        # Raced cleanup or an unreadable child: the sample is not complete.
                        complete = False
        except FileNotFoundError:
            # The whole tree is gone (or a job subtree was cleaned up between listing and open).
            continue
        except OSError:
            complete = False
    return StagingSample(
        bytes=total,
        files=files,
        complete=complete,
        seconds=max(0.0, clock() - started),
        completed_at=wall_clock(),
    )


class StagingBytesCollector(Collector):
    """Expose cached staging totals while a background task refreshes the tree."""

    def __init__(
        self,
        root: Path,
        *,
        interval_seconds: Callable[[], float] = sample_interval_seconds,
        clock: Callable[[], float] = time.time,
    ):
        self.root = root
        self._interval_seconds = interval_seconds
        self._clock = clock
        self._sample: StagingSample | None = None
        self._refresh_failed = False

    def refresh(self) -> StagingSample:
        """Refresh the cached tree totals; callers must keep this off the scrape path."""
        sample = measure(
            self.root,
            entry_limit=max_entries(),
            time_limit=max_scan_seconds(),
            wall_clock=self._clock,
        )
        self._sample = sample
        self._refresh_failed = False
        return sample

    async def refresh_forever(self) -> None:
        """Refresh off the event loop and independently of Prometheus scrapes."""
        from utils.executors import run_blocking, storage_executor

        while True:
            try:
                await run_blocking(storage_executor, self.refresh)
            except Exception:
                # Preserve the last sample and age; a failed refresh must not
                # make a scrape perform the walk synchronously as a fallback.
                self._refresh_failed = True
            await asyncio.sleep(self._interval_seconds())

    def collect(self):
        sample = self._sample
        if sample is None:
            # No completed background walk yet. Keep byte totals absent instead
            # of blocking the scrape to produce the first sample.
            yield GaugeMetricFamily(PREFIX + 'scan_complete', '1 when the last staging walk covered the tree', value=0)
            return
        age = max(0.0, self._clock() - sample.completed_at)
        yield GaugeMetricFamily(
            PREFIX + 'local_bytes',
            'Regular-file bytes in this instance syncing/ tree at the last completed walk',
            value=sample.bytes,
        )
        yield GaugeMetricFamily(
            PREFIX + 'local_files',
            'Regular files in this instance syncing/ tree at the last completed walk',
            value=sample.files,
        )
        yield GaugeMetricFamily(
            PREFIX + 'scan_complete',
            '1 when the last staging walk covered the tree within its bounds',
            value=1 if sample.complete and not self._refresh_failed else 0,
        )
        yield GaugeMetricFamily(
            PREFIX + 'sample_age_seconds',
            'Seconds since the last completed staging walk started publishing',
            value=age,
        )
        yield GaugeMetricFamily(
            PREFIX + 'scan_seconds',
            'Seconds the last staging walk took',
            value=sample.seconds,
        )


_started = False


def start_staging_sampler(root: Path | str | None = None, *, registry: CollectorRegistry | None = None) -> bool:
    """Register the one sampler for this process; a second call is a no-op.

    Call from the instance maintenance leader only. Returns whether it registered.
    """
    global _started
    if _started:
        return False
    collector = StagingBytesCollector(Path(root or 'syncing'))
    (registry or REGISTRY).register(collector)
    from utils.executors import start_background_task

    start_background_task(collector.refresh_forever(), name='sync_staging_sample_refresh')
    _started = True
    return True
