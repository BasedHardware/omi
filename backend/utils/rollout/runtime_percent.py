# LIFECYCLE: permanent
"""Runtime cohort percents and the legacy_sync mode from `rollout_cohorts/_ramp` (contract (f)).

The same cache also serves `rollout_cohorts/_ramp_ceiling` (SCA-6559), a lower-only ceiling on an
env percent: absent means env applies, a read error holds the last value only while the last
successful read is at most CEILING_HOLD_SECONDS old (then 0), and a process that never read the
document serves 0. A decision never uses a value older than CEILING_MAX_AGE_SECONDS while reads
succeed, so an idle process cannot route on a value from before a trip.

One process-wide cache entry with a 30s TTL. Reads run on the rollout executor, never on the
event loop, with a 1s timeout and SDK retries off. On a read error or a malformed document the
last-known-good value is served indefinitely (source="lkg"). A cold start serves zero while
its first read is pending; after a confirmed read error or missing config, it may use the
caller's env_default. A value is never raised above LKG on error. The bucket functions in
config/ are untouched; only the percent source moves here.

Legacy retirement keeps its last-known-good mode on a read error, like the other
percents. It used to serve mode on until a successful read, which re-created a
few hundred legacy jobs a week from transient read errors after legacy went dark
(SCA-2965, 2026-11-27); batch, not legacy, is now the known-good lane. A process
that never read the document still serves on.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
import contextvars
from dataclasses import dataclass
import datetime as dt
import logging
import math
import os
from threading import RLock
import time
from types import MappingProxyType
from typing import Any, Callable, Iterable, Literal, Mapping
from weakref import WeakSet

from prometheus_client import CollectorRegistry, Gauge, REGISTRY
from prometheus_client.metrics_core import Metric
from prometheus_client.registry import Collector

from config import record_wal_storage, rollout_cohorts as policy
from config.policy.batch import COHORT_SALTS, cohort_bucket
from config.rollout_cohorts import rollout_environment
from database import rollout_cohorts as store
from utils import executors

RAMP_NAMES = store.RAMP_NAMES
RAMP_DOC_ID = store.RAMP_DOC_ID
RAMP_ENVS = store.RAMP_ENVS
LEGACY_SYNC_MODES = store.LEGACY_SYNC_MODES
TTL_SECONDS = 30.0
COLD_READ_WAIT_SECONDS = 1.25
LKG_ALERT_SECONDS = 300.0
CEILING_MAX_AGE_SECONDS = 2 * TTL_SECONDS
CEILING_HOLD_SECONDS = 300.0  # since the last successful read, not the first error
NO_CEILING = 100.0
SOURCES = ('firestore', 'lkg', 'env_default', 'pending')

LegacySyncMode = Literal['on', 'draining', 'dark']
logger = logging.getLogger(__name__)

RUNTIME_PERCENT_SOURCE = Gauge(
    'omi_runtime_percent_source',
    'Current source of runtime percents (1 for the active source): firestore, lkg, env_default, or pending.',
    ['source', 'revision', 'revision_name'],
    registry=None,
    multiprocess_mode='liveall',
)
RUNTIME_PERCENT_ERROR_SECONDS = Gauge(
    'omi_runtime_percent_read_error_seconds',
    'Seconds since `_ramp` reads started failing; 0 while reads succeed. Alert above 300.',
    ['revision', 'revision_name'],
    registry=None,
    multiprocess_mode='liveall',
)
RUNTIME_PERCENT_VALUE = Gauge(
    'omi_runtime_percent',
    'Runtime rollout control after nesting clamp. Go Batch reports the cached control, not admission eligibility.',
    ['name', 'revision', 'revision_name'],
    registry=None,
    multiprocess_mode='liveall',
)
RAMP_CEILING = Gauge(
    'omi_ramp_ceiling',
    'Lower-only ceiling in effect on an env percent (100 = none).',
    ['name', 'revision', 'revision_name'],
    registry=None,
    multiprocess_mode='liveall',
)


@dataclass(frozen=True)
class RampSnapshot:
    """Frozen view of one environment's `_ramp` entry as this process currently serves it."""

    revision: int  # 0 when no document exists
    percents: Mapping[str, float]
    legacy_sync: LegacySyncMode
    locked_by: str | None
    source: Literal['firestore', 'lkg', 'env_default', 'pending']
    env: str | None = None
    updated_at: str | None = None
    updated_by: str | None = None
    reason: str | None = None
    error_seconds: float = 0.0
    expires: float = float('inf')


class RampEnvironmentError(ValueError):
    """The process identity does not map to a `_ramp` environment."""


def deployment_env() -> str:
    """`OMI_DEPLOYMENT` when set (staging), else rollout_environment()."""
    deployment = os.getenv('OMI_DEPLOYMENT', '').strip().lower()
    env = deployment or rollout_environment()
    if env not in RAMP_ENVS:
        raise RampEnvironmentError('unsupported ramp environment')
    return env


def clamp_nesting(percents: Mapping[str, float]) -> dict[str, float]:
    """Batch-nested names and legacy retirement never exceed batch admission at read time."""
    clamped = dict(percents)
    for name in store.BATCH_NESTED_RAMP_NAMES:
        if name in clamped:
            clamped[name] = min(clamped[name], clamped.get('batch-pipeline', 0.0))
    if 'legacy-sync' in clamped:
        clamped['legacy-sync'] = min(clamped['legacy-sync'], clamped.get('batch-pipeline', 0.0))
    return clamped


@dataclass
class _Loaded:
    env: str
    revision: int
    env_doc: dict[str, Any] | None  # None: no document or no entry for this env (nothing configured)
    read_at: float = 0.0  # monotonic start of the read that produced it


def _submit_read(fn: Callable[[], None]) -> Future:
    return executors.get_rollout_executor().submit(contextvars.Context().run, fn)  # never inherit request context


_background_submitter: Callable[[Callable[[], None]], Any] | None = _submit_read


class _RampCache:
    served_on_error = 'lkg_or_env_default'

    def __init__(self, reader: Callable[[], dict[str, Any] | None]):
        self.reader = reader
        self.lock = RLock()
        self.loaded: _Loaded | None = None
        self.expires = float('-inf')
        self.inflight: Future | None = None
        self.error_since: float | None = None

    def _refresh(self, done: Future) -> None:
        # Expiry runs from the read's start: a read that returns, or is installed,
        # late never extends the life of the value it saw (SCA-9064).
        started = time.monotonic()
        try:
            env = deployment_env()
            document = self.reader()
            entry = document['envs'].get(env) if document is not None else None
            loaded = _Loaded(env, document['revision'] if document is not None else 0, entry, started)
        except Exception:
            # SDK errors can carry paths and payloads; keep the line content-free.
            logger.warning('event=runtime_percent_read outcome=error served=%s', self.served_on_error)
            with self.lock:
                if self.error_since is None:
                    self.error_since = time.monotonic()
                self.expires = started + TTL_SECONDS
                self.inflight = None
            self._publish()
            done.set_result(None)
            return
        with self.lock:
            self.loaded = loaded
            self.error_since = None
            self.expires = started + TTL_SECONDS
            self.inflight = None
        self._publish()
        done.set_result(None)

    def _publish(self) -> None:
        _export(self.snapshot_now())

    def _must_wait(self) -> bool:
        return self.loaded is None

    def start_refresh(self) -> Future | None:
        """Start at most one read; returns the in-flight future."""
        with self.lock:
            if self.inflight is not None:
                return self.inflight
            if time.monotonic() < self.expires:
                return None
            done: Future = Future()
            self.inflight = done
        try:
            if _background_submitter is None:
                raise RuntimeError('rollout executor not configured')
            _background_submitter(lambda: self._refresh(done))
        except Exception:
            logger.warning('event=runtime_percent_read outcome=not_scheduled served=%s', self.served_on_error)
            with self.lock:
                now = time.monotonic()
                if self.error_since is None:
                    self.error_since = now
                self.expires = now + TTL_SECONDS
                self.inflight = None
            done.set_result(None)
        return done

    def refresh_for_read(self) -> None:
        pending = self.start_refresh()
        if pending is not None and self._must_wait() and not _on_event_loop():
            # Cold start off the loop: give the first read a bounded chance so the first
            # requests do not run on env defaults. Never waits on the event loop.
            try:
                pending.result(timeout=COLD_READ_WAIT_SECONDS)
            except Exception:
                pass

    def snapshot(self) -> RampSnapshot:
        self.refresh_for_read()
        return self.snapshot_now()

    def snapshot_now(self) -> RampSnapshot:
        with self.lock:
            loaded, error_since = self.loaded, self.error_since
            pending = self.inflight is not None
            expires = self.expires
        error_seconds = 0.0 if error_since is None else max(0.0, time.monotonic() - error_since)
        if loaded is None:
            return RampSnapshot(
                revision=0,
                percents=MappingProxyType({}),
                legacy_sync='on',
                locked_by=None,
                source='env_default' if error_since is not None or not pending else 'pending',
                error_seconds=error_seconds,
            )
        source: Literal['firestore', 'lkg', 'env_default', 'pending']
        if error_since is not None:
            source = 'lkg'
        elif loaded.env_doc is None:
            source = 'env_default'
        else:
            source = 'firestore'
        doc = loaded.env_doc or store.empty_ramp_env()
        return RampSnapshot(
            revision=loaded.revision,
            percents=MappingProxyType(clamp_nesting(doc['percents'])),
            legacy_sync=doc['legacy_sync'],
            locked_by=doc['locked_by'],
            source=source,
            env=loaded.env,
            updated_at=doc['updated_at'],
            updated_by=doc['updated_by'],
            reason=doc['reason'],
            error_seconds=error_seconds,
            expires=expires,
        )

    def invalidate(self) -> None:
        with self.lock:
            self.expires = float('-inf')


class _CeilingCache(_RampCache):
    """The `_ramp_ceiling` document through the `_ramp` cache: same TTL, executor, timeout and LKG."""

    served_on_error = 'lkg_or_zero'

    def _publish(self) -> None:
        _export_ceiling(self)

    def _must_wait(self) -> bool:
        loaded = self.loaded
        return loaded is None or time.monotonic() - loaded.read_at > CEILING_MAX_AGE_SECONDS

    def ceiling(self, name: str) -> float | None:
        """The cached ceiling, or 0 when never read or last read over CEILING_HOLD_SECONDS ago.

        None while a read is pending with nothing usable: no value yet, or one past
        CEILING_MAX_AGE_SECONDS (its refresh is queued behind other work). Routing
        treats None as private and the gauge reports nothing. A failed read is not
        pending: it keeps the last value, up to the hold limit.
        """
        with self.lock:
            unresolved = self.inflight is not None and self.error_since is None and self._must_wait()
            if unresolved:
                return None
            if self.loaded is None or time.monotonic() - self.loaded.read_at > CEILING_HOLD_SECONDS:
                return 0.0
            return (self.loaded.env_doc or {}).get('ceilings', {}).get(name, NO_CEILING)


def _export_ceiling(cache: _CeilingCache) -> bool:
    """False when there is nothing to report yet. Telemetry never changes routing."""
    try:
        identity = {'revision': runtime_revision(), 'revision_name': os.getenv('K_REVISION', '')}
        exported = False
        for name in store.CEILING_NAMES:
            value = cache.ceiling(name)
            if value is not None:
                RAMP_CEILING.labels(name=name, **identity).set(value)
                exported = True
        return exported
    except Exception:
        logger.warning('event=runtime_percent_export outcome=error')
        return False


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def runtime_revision() -> str:
    """Immutable serving artifact identity; never use the mutable ramp document revision."""
    return (
        os.getenv('K_REVISION')
        or os.getenv('ROLLOUT_POD_TEMPLATE_HASH')
        or os.getenv('OMI_BACKEND_RELEASE_SHA')
        or 'unknown'
    )


def effective_percents(snapshot: RampSnapshot) -> dict[str, float]:
    """Export numeric controls using the consuming config parsers.

    Export the numeric controls even when a UID cohort/enable switch prevents a
    particular request from using them. Invalid summary config stays NaN so a
    guard cannot mistake it for a qualified zero.
    """
    from config import directory_routing
    from config.policy.batch import parse_percent, rollout_env_percents

    def percent(name: str, default: float) -> float:
        return _snapshot_percent(snapshot, name, default)

    defaults = rollout_env_percents()
    batch = percent('batch-pipeline', defaults['batch-pipeline'])
    try:
        owner_default = directory_routing.new_owner_percent_env()
    except ValueError:
        owner_default = math.nan
    return {
        # Idle scrapes can be 60s apart. Report the last Firestore control while
        # refreshing; only admission needs a grant younger than the 30s TTL.
        store.GO_BATCH_BUCKET_PERCENT: (
            snapshot.percents.get(store.GO_BATCH_BUCKET_PERCENT, math.nan)
            if snapshot.source == 'firestore'
            else percent(store.GO_BATCH_BUCKET_PERCENT, math.nan if snapshot.source == 'lkg' else 0.0)
        ),
        'batch-pipeline': batch,
        # First-summary deadlines graduated to every owner on 2026-11-09.
        'first-summary': 100.0,
        'batch-live-stt-retire': min(percent('batch-live-stt-retire', defaults['batch-live-stt-retire']), batch),
        'legacy-sync': percent('legacy-sync', 0.0),
        'batch-vendor-routing': min(
            percent('batch-vendor-routing', parse_percent(os.getenv('BATCH_VENDOR_ROUTING_PERCENT', '0'))), batch
        ),
        'new-owner-cell1': percent('new-owner-cell1', owner_default),
        # Telemetry only. Go ordinary-sync admission is retired (Wave B2); nothing reads these to decide.
        'go-finalization': percent('go-finalization', 0.0),
        store.GO_FINALIZATION_BUCKET_PERCENT: percent(store.GO_FINALIZATION_BUCKET_PERCENT, 0.0),
    }


def _export(snapshot: RampSnapshot) -> bool:
    try:
        _export_values(snapshot)
        return True
    except Exception:
        # Telemetry must never change admission or strand a refresh Future.
        logger.warning('event=runtime_percent_export outcome=error')
        # The sync parent may be reading mmap gauges. Invalidate previous
        # adoption evidence rather than refreshing stale values on every scrape.
        try:
            identity = {'revision': runtime_revision(), 'revision_name': os.getenv('K_REVISION', '')}
            for source in SOURCES:
                RUNTIME_PERCENT_SOURCE.labels(source=source, **identity).set(0)
            for name in RAMP_NAMES:
                RUNTIME_PERCENT_VALUE.labels(name=name, **identity).set(math.nan)
        except Exception:
            pass  # A broken metrics sink cannot change the serving result.
        return False


def _export_values(snapshot: RampSnapshot) -> None:
    values = effective_percents(snapshot)
    identity = {'revision': runtime_revision(), 'revision_name': os.getenv('K_REVISION', '')}
    for source in SOURCES:
        RUNTIME_PERCENT_SOURCE.labels(source=source, **identity).set(1 if snapshot.source == source else 0)
    RUNTIME_PERCENT_ERROR_SECONDS.labels(**identity).set(snapshot.error_seconds)
    for name, value in values.items():
        RUNTIME_PERCENT_VALUE.labels(name=name, **identity).set(value)


class RuntimePercentCollector(Collector):
    """Refresh via the serving TTL on scrape, including idle processes.

    Describe is deliberately IO-free: registering the exporter must not read
    Firestore. Private worker registries use this same collector as Cloud Run.
    """

    def describe(self) -> Iterable[Metric]:
        for gauge in (RUNTIME_PERCENT_VALUE, RUNTIME_PERCENT_SOURCE, RUNTIME_PERCENT_ERROR_SECONDS, RAMP_CEILING):
            yield from gauge.describe()

    def collect(self) -> Iterable[Metric]:
        # The ceiling is read only while the env percent it limits is above 0.
        if record_wal_storage.raw_live_env_percent() > 0:
            # Unlike the percents below, wait for a stale value: this gauge is the rollback readback.
            _ceiling_cache.refresh_for_read()
            if _export_ceiling(_ceiling_cache):
                yield from RAMP_CEILING.collect()
        # Scrapes are synchronous: schedule IO, but never use the serving
        # reader's bounded cold-start wait or publish a pending zero as adoption.
        _cache.start_refresh()
        snapshot = _cache.snapshot_now()
        if snapshot.source == 'pending' or not _export(snapshot):
            return
        for gauge in (RUNTIME_PERCENT_VALUE, RUNTIME_PERCENT_SOURCE, RUNTIME_PERCENT_ERROR_SECONDS):
            yield from gauge.collect()


_collector = RuntimePercentCollector()
_registries: WeakSet[CollectorRegistry] = WeakSet()
_registry_lock = RLock()


def register_runtime_percent(registry: CollectorRegistry = REGISTRY) -> None:
    """Idempotent, IO-free wiring for every serving registry."""
    with _registry_lock:
        if registry not in _registries:
            registry.register(_collector)
            _registries.add(registry)


def _read_ramp_document() -> dict[str, Any] | None:
    return store.read_ramp()


_cache = _RampCache(_read_ramp_document)


def _read_ceiling_document() -> dict[str, Any] | None:
    return store.read_ramp_ceiling()


_ceiling_cache = _CeilingCache(_read_ceiling_document)


def runtime_ceiling(name: str) -> float:
    """The `_ramp_ceiling` value for this environment. Never raises; unresolved serves 0."""
    try:
        _ceiling_cache.refresh_for_read()
        if os.getenv('PROMETHEUS_MULTIPROC_DIR'):
            _export_ceiling(_ceiling_cache)
        value = _ceiling_cache.ceiling(name)
        return 0.0 if value is None else value
    except Exception:
        logger.warning('event=runtime_percent_read outcome=snapshot_failed served=ceiling_zero')
        return 0.0


def ramp_snapshot() -> RampSnapshot:
    return _cache.snapshot()


def runtime_percent(name: str, *, env_default: float) -> float:
    """The `_ramp` percent for this environment, else env_default. Never raises on a serving path."""
    if name not in RAMP_NAMES:
        return env_default
    try:
        snapshot = ramp_snapshot()
        # Also writes mmap gauges in isolated sync children, whose parent scrapes
        # their live values rather than reading a different process's cache.
        if os.getenv('PROMETHEUS_MULTIPROC_DIR'):
            _export(snapshot)
        return _snapshot_percent(snapshot, name, env_default)
    except Exception:
        logger.warning('event=runtime_percent_read outcome=snapshot_failed served=env_default')
        return env_default


def _snapshot_percent(snapshot: RampSnapshot, name: str, env_default: float) -> float:
    if name == store.GO_BATCH_BUCKET_PERCENT and (
        snapshot.source != 'firestore' or time.monotonic() >= snapshot.expires
    ):
        return env_default
    if snapshot.source == 'pending':
        return 0.0
    return snapshot.percents.get(name, env_default)


def legacy_sync_mode(uid: str | None = None) -> LegacySyncMode:
    """Retire only the stable cohort; absent/invalid scope keeps legacy on.

    Ownerless maintenance may stop globally only at an explicit 100%. The mode
    and percent come from one snapshot, so rollback remains one mode write. A
    read error keeps the last-known-good snapshot (source ``lkg``), so a
    transient error never re-opens legacy admission once it is dark.
    """
    try:
        snapshot = ramp_snapshot()
        mode = snapshot.legacy_sync
        percent = snapshot.percents.get('legacy-sync', 0.0)
        batch_percent = snapshot.percents.get('batch-pipeline', 0.0)
        if (
            snapshot.source not in ('firestore', 'lkg')
            or mode not in LEGACY_SYNC_MODES
            or any(
                isinstance(value, bool) or not math.isfinite(value) or not 0 <= value <= 100
                for value in (percent, batch_percent)
            )
        ):
            return 'on'
        percent = min(percent, batch_percent)
        if uid is None:
            return mode if percent == 100 else 'on'
        if not policy.valid_uid(uid) or cohort_bucket(uid, COHORT_SALTS['batch-pipeline']) >= percent:
            return 'on'
        return mode
    except Exception:
        logger.warning('event=runtime_percent_read outcome=snapshot_failed served=on')
        return 'on'


async def warm_ramp() -> None:
    """Await the first read from async code without blocking the loop (bounded)."""
    pending = _cache.start_refresh()
    if pending is None or pending.done():
        return
    try:
        await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(pending)), timeout=COLD_READ_WAIT_SECONDS)
    except asyncio.TimeoutError:
        pass


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _log_value(field_name: str, value: Any) -> str:
    if field_name == 'locked_by':
        return 'set' if value else 'none'
    return str(value)


def write_ramp(
    env: str,
    change: Mapping[str, Any],
    *,
    expected_revision: int,
    actor: str,
    reason: str,
    gate_verdict: Mapping[str, Any] | None = None,
    firestore_client: Any | None = None,
) -> int:
    """CAS write of one environment's entry plus its history row; used only by the controller and ramp_set.

    Raises store.RampRevisionConflict when the revision moved and store.RampDocumentError on a change
    that violates the schema (range, unknown names, nesting).
    """
    revision, before, after = store.write_ramp(
        env,
        change,
        expected_revision=expected_revision,
        actor=actor,
        reason=reason,
        gate_verdict=gate_verdict,
        at=_utc_now_iso(),
        firestore_client=firestore_client,
    )
    fields: list[tuple[str, Any, Any]] = [
        (name, before['percents'].get(name), after['percents'].get(name))
        for name in RAMP_NAMES
        if before['percents'].get(name) != after['percents'].get(name)
    ]
    for field_name in ('legacy_sync', 'locked_by'):
        if field_name in change:
            fields.append((field_name, before[field_name], after[field_name]))
    for name, old, new in fields or [('none', None, None)]:
        logger.info(
            'event=ramp_write env=%s name=%s before=%s after=%s revision=%d actor=%s reason=%s',
            env,
            name,
            _log_value(name, old),
            _log_value(name, new),
            revision,
            actor,
            reason,
        )
    _cache.invalidate()
    return revision


def write_ramp_ceiling(
    env: str,
    name: str,
    value: float | None,
    *,
    expected_revision: int,
    actor: str,
    reason: str,
    release_go: str | None = None,
    firestore_client: Any | None = None,
) -> int:
    """CAS set or clear of one environment's ceiling plus its history row; used by ramp_set."""
    revision, before, after = store.write_ramp_ceiling(
        env,
        name,
        value,
        expected_revision=expected_revision,
        actor=actor,
        reason=reason,
        release_go=release_go,
        at=_utc_now_iso(),
        firestore_client=firestore_client,
    )
    logger.info(
        'event=ramp_ceiling_write env=%s name=%s before=%s after=%s revision=%d actor=%s reason=%s',
        env,
        name,
        before['ceilings'].get(name),
        after['ceilings'].get(name),
        revision,
        actor,
        reason,
    )
    _ceiling_cache.invalidate()
    return revision


def configure_runtime_percent() -> None:
    """Bind the config-layer percent and legacy_sync seams to this runtime reader."""
    policy.configure_runtime_percent(
        lambda name, env_default: runtime_percent(name, env_default=env_default), legacy_sync_mode, runtime_ceiling
    )
    register_runtime_percent()
