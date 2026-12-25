"""Shadow sizing of one fleet-wide sweep discoverer (SCA-6814 Phase 0). Metrics only.

Reads nothing: owner keys come from result documents the sweep's discovery
query already streamed (``snapshots``). Never raises into the sweep and never
changes what it reads, claims, drains or writes. Exports only bounded labels
and HLL ranks (``projection_overlap``), never owner or row identifiers.

Fleet readout per 10-minute window: visits / HLL-union distinct of
``sweep_rows`` is the sweep's redundancy; distinct ``sweep_rows`` against the
per-instance rate of the leader-capacity counter says whether one scanner fits.
"""

import logging
import threading
import time
from collections import Counter
from typing import Any

from utils.batch_pipeline import projection_overlap
from utils.batch_pipeline.metrics import (
    SWEEP_SHADOW_LEADER_CAPACITY,
    SWEEP_SHADOW_OUTCOMES,
    SWEEP_SHADOW_OWNER_MISSING,
    SWEEP_SHADOW_OWNER_SHARD,
    SWEEP_SHADOW_READS,
    SWEEP_SHADOW_ROWS,
    SWEEP_SHADOW_SHARDS,
)
from utils.batch_pipeline.scheduler import owner_key

logger = logging.getLogger(__name__)
WARN_INTERVAL_SECONDS = 300.0
_warned_at = [float('-inf')]
_warn_lock = threading.Lock()


def warn_failure(stage: str) -> None:
    """At most one warning per interval per process; never the exception payload (rows or keys)."""
    now = time.monotonic()
    with _warn_lock:
        if now - _warned_at[0] < WARN_INTERVAL_SECONDS:
            return
        _warned_at[0] = now
    logger.warning('event=batch_projection action=sweep_shadow outcome=observer_error stage=%s', stage)


def owner_shard(key: object) -> int | None:
    """Shard of a sha256-hex owner_key, or None when the key is unusable."""
    if not isinstance(key, str) or len(key) < 8:
        return None
    try:
        return int(key[:8], 16) % SWEEP_SHADOW_SHARDS
    except ValueError:
        return None


def snapshot_owner_key(snapshot: Any) -> str | None:
    """The usable owner_key of an already-read result document (a Firestore DocumentSnapshot), else None."""
    try:
        key = snapshot.get('owner_key')  # One field; not a whole-document copy.
    except Exception:
        return None
    return key if isinstance(key, str) and owner_shard(key) is not None else None


class SweepShadow:
    """One sweep pass's tally. Disabled (namespace None) it does nothing at all."""

    def __init__(self, namespace: str | None):
        self.namespace = namespace
        self.rows: Counter[tuple[str, str]] = Counter()
        self.requested: set[str] = set()

    def snapshots(self) -> dict | None:
        """A dict for discovery to fill with documents it already read; None keeps the exact legacy call."""
        return {} if self.namespace is not None else None

    def page(self, streamed: list[tuple[str, Any, str]] | None, capacity: int, *, read: str | None = None) -> None:
        """One sweep read: every row its page queries streamed (``ProjectionDiscovery.streamed``).

        Counted before the offered-row and outbox filters, so a blocked recent row that the
        newest read streams again but does not return is still a visit: it was read and billed.
        ``read`` overrides each row's own label (the finish page).
        """
        if self.namespace is None:
            return
        try:
            streamed = streamed or []
            projection_overlap.observe_page(self.namespace, [sid for sid, _, _ in streamed], 'sweep_rows')
            owners: dict[str, None] = {}
            missing: Counter[str] = Counter()
            for _, snapshot, row_read in streamed:
                key = None if snapshot is None else snapshot_owner_key(snapshot)
                if key is None:
                    missing[read or row_read] += 1
                else:
                    owners[key] = None
            projection_overlap.observe_page(self.namespace, list(owners), 'sweep_owners')
            shards = Counter(owner_shard(key) for key in owners)
            for shard, n in shards.items():
                SWEEP_SHADOW_OWNER_SHARD.labels(str(SWEEP_SHADOW_SHARDS), str(shard)).inc(n)
            for label, n in missing.items():
                if label in SWEEP_SHADOW_READS:
                    SWEEP_SHADOW_OWNER_MISSING.labels(label).inc(n)
            SWEEP_SHADOW_LEADER_CAPACITY.inc(max(0, capacity))
        except Exception:
            warn_failure('page')

    def row(self, read: str, outcome: str) -> None:
        if self.namespace is not None:
            self.rows[read, outcome] += 1

    def request(self, owner_id: str) -> None:
        if self.namespace is not None:
            self.requested.add(owner_id)

    def finish(self) -> None:
        if self.namespace is None:
            return
        try:
            for (read, outcome), n in self.rows.items():
                if read in SWEEP_SHADOW_READS and outcome in SWEEP_SHADOW_OUTCOMES:
                    SWEEP_SHADOW_ROWS.labels(read, outcome).inc(n)
            # Same keying as ``sweep_owners`` so the two sketches union and compare.
            projection_overlap.observe_page(
                self.namespace, [owner_key(owner_id) for owner_id in self.requested], 'sweep_requested'
            )
        except Exception:
            warn_failure('pass')
        finally:
            self.rows.clear()
            self.requested.clear()
