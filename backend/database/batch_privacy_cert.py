"""SCA-3508 (c'): the shared owner privacy certificate.

A certificate is a Redis entry minted ONLY by a transactional live authority
walk that allowed. It records the owner token version and generation the walk
saw, the conversation ids (and redirect hops) it verified, the global epoch,
and ``issued_at``: the server ``read_time`` of the walk's earliest read.

A check accepts it only when ALL of these hold, else it walks live:
- this check's own token read (inside the caller's transaction) has the same
  token version and generation, and the owner is not blocked, purging or
  memo_blocked (``token_version`` returns None for those);
- every requested id is covered;
- the entry's global epoch equals this process's current epoch, which is
  readable, well-formed and not frozen;
- ``token.read_time + S <= issued_at + L(site)``, all server time. ``L`` is a
  static property of the checking site (300 s at intake, 900 s after it).
  ``S`` is 270 s for transactional checks: Firestore's server-enforced
  maximum transaction lifetime, so a Commit served by a certificate cannot take
  effect after ``issued_at + L`` whatever its RPC outcome (intake therefore
  accepts only for 30 s after issue). ``enforce_commit`` adds a tighter
  normal-case limit (abort when more than 20 s passed since the accepting token
  read was sent, otherwise a 10 s Commit deadline and no hidden resend); it is
  not part of the safety bound. ``S`` is 5 s for nontransactional pre-call
  checks, whose caller must start the call within 5 s of the token read or
  check again.

Acceptance is attempt-local: it is keyed to the Firestore transaction id and
never carried to a retry, which reads a new token and re-evaluates.
Fail-safe: an unknown ``BPP_CERT_MODE`` value is ``off``; any Redis, epoch or
parsing fault walks live; an unreadable token keeps today's behaviour (raise).

Drain (console edits and restores, ``scripts/bpp_cert_epoch.py``): the epoch
document carries a monotonic ``seq``. A process installs an epoch read only if
its ``seq`` is not lower than the highest it holds and the read was sent after
the one it holds, and serves it for at most 60 s from when that read was SENT,
so authority read before a freeze is unusable 60 s after the freeze commits.
Acceptance is registered under the same lock against the installed epoch
(``bpp_cert_inflight``) and ends on every terminal path; a commit with an
unknown outcome stays counted until its server deadline. Every process exports
``bpp_global_epoch_seen`` from its cache after each install.
"""

# LIFECYCLE: permanent

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
import hashlib
import logging
import os
import socket
import threading
import time
from typing import Any

from google.api_core import exceptions as google_errors
from prometheus_client import Counter, Gauge

from database import batch_privacy_owner_cache as storage
from database.batch_privacy_attempt import token_version

logger = logging.getLogger(__name__)

BPP_CERT_MODE_ENV = 'BPP_CERT_MODE'
MODES = ('off', 'shadow', 'on')

COMMIT_BUDGET_SECONDS = 20.0  # B: monotonic, accepting token read sent -> Commit sent (normal-case limit)
COMMIT_DEADLINE_SECONDS = 10.0  # C: Commit RPC deadline (normal-case limit, not the safety bound)
# Firestore's server-enforced maximum transaction lifetime: a Commit cannot take
# effect more than 270 s after its transaction began, and the token read is
# inside that transaction. This, not the client RPC deadline, is the bound.
FIRESTORE_TRANSACTION_LIFETIME_SECONDS = 270.0
# S for transactional checks: the whole server bound is reserved inside L, so a
# commit served by a certificate lands no later than issued_at + L.
TRANSACTIONAL_MARGIN_SECONDS = FIRESTORE_TRANSACTION_LIFETIME_SECONDS
PRECALL_MARGIN_SECONDS = 5.0  # S for nontransactional pre-call checks
INTAKE_LIFETIME_SECONDS = 300.0
POST_INTAKE_LIFETIME_SECONDS = 900.0

# Static site table: (L, transactional). A site that is not listed never uses a
# certificate. The store flush is intake (300 s) unless the caller declared a
# post-intake scope, so an undeclared admission path can never get 900 s.
SITES: dict[str, tuple[float, bool]] = {
    'store_intake': (INTAKE_LIFETIME_SECONDS, True),
    'store_post_intake': (POST_INTAKE_LIFETIME_SECONDS, True),
    'projection_session': (POST_INTAKE_LIFETIME_SECONDS, True),
    'stt_precall': (POST_INTAKE_LIFETIME_SECONDS, False),
    'summary_precall': (POST_INTAKE_LIFETIME_SECONDS, False),
}
FALLBACK_REASONS = (
    'miss',
    'expired',
    'scope',
    'epoch',
    'redis_down',
    'mismatch',
    'ineligible',
    'commit_budget',
    'precall_stale',
    'scope_ended',
    'unheld',
)
OUTCOMES = ('agree', 'cert_allow_full_deny', 'cert_deny_full_allow')
# Comparison cohorts: 'shadow' owners (env shadow, or outside the serving uid
# cohort) and the 'sample' of serving-cohort owners whose live walk keeps
# deciding while `on`, so unsafe allows stay measurable during every ramp hold.
COHORTS = ('shadow', 'sample')
PARALLEL_SAMPLE_BASIS_POINTS = 100  # 1 % of serving-cohort owners, by a uid hash independent of the lever's

DECISIONS = Counter(
    'bpp_cert_decision_total',
    'Certificate candidate versus the serving authority decision, per checking site and comparison cohort',
    ['site', 'cohort', 'outcome'],
)
FALLBACKS = Counter(
    'bpp_cert_fallback_total',
    'Certificate checks that walked live, by site and reason',
    ['site', 'reason'],
)
HITS = Counter('bpp_cert_hit_total', 'Certificate acceptances by site and mode', ['site', 'mode'])
MINTS = Counter('bpp_cert_mint_total', 'Certificate mints and refusals to mint, by site', ['site', 'result'])
EPOCH_FETCHES = Counter('bpp_cert_global_epoch_fetch_total', 'Global epoch document reads', ['result'])
EPOCH_STATE = Gauge('bpp_cert_global_epoch_state', 'This process: 1 for the current global epoch state', ['state'])
MODE_STATE = Gauge('bpp_cert_mode', 'This process: 1 for the BPP_CERT_MODE it last read', ['mode'])
for _site in SITES:
    for _cohort in COHORTS:
        for _outcome in OUTCOMES:
            DECISIONS.labels(_site, _cohort, _outcome)
        HITS.labels(_site, _cohort)
    for _reason in FALLBACK_REASONS:
        FALLBACKS.labels(_site, _reason)
for _mode in MODES:
    MODE_STATE.labels(_mode)

_warned: set[str] = set()


def mode(environ=None) -> str:
    """``off``, ``shadow`` or ``on``. Unset or any unknown value is ``off`` (fail safe).

    A ``shadow`` left past its registry expiry (config/shadow_expiry.py) is ``off``.
    """
    from config import refactor_modes

    if environ is None:
        raw = os.environ.get(BPP_CERT_MODE_ENV, '').strip().lower()
    else:
        raw = environ.get(BPP_CERT_MODE_ENV, '').strip().lower()
    value = raw if raw in MODES else 'off'
    # The shared parser applies the registry shadow expiry (config/shadow_expiry.py).
    if (
        value == 'shadow'
        and refactor_modes.mode(BPP_CERT_MODE_ENV, 'off', environ={BPP_CERT_MODE_ENV: 'shadow'}) == 'off'
    ):
        value = 'off'
    if raw and raw not in MODES and raw not in _warned:
        _warned.add(raw)
        logger.warning('%s has an unknown value; treating it as off', BPP_CERT_MODE_ENV)
    try:
        for name in MODES:
            MODE_STATE.labels(name).set(1 if name == value else 0)
    except Exception:
        pass
    return value


def parallel_sample(uid: str) -> bool:
    digest = hashlib.sha256(f'bpp_cert_parallel_walk:{uid}'.encode()).digest()
    return int.from_bytes(digest[:8], 'big') % 10_000 < PARALLEL_SAMPLE_BASIS_POINTS


def owner_mode(uid: str, environ=None) -> str:
    """``off``, ``shadow``, ``sample`` or ``on`` for one owner.

    ``on`` serves only the ``bpp_shared_owner_cache`` uid cohort (Release ramps it
    1 -> 10 -> 50 -> 100 %); every other owner stays in ``shadow``. A 1 % uid
    ``sample`` of the serving cohort keeps walking live and comparing, as shadow does.
    """
    from config.firestore_read_levers import lever_enabled

    current = mode(environ)
    if current != 'on':
        return current
    if not lever_enabled('bpp_shared_owner_cache', uid):
        return 'shadow'
    return 'sample' if parallel_sample(uid) else 'on'


def fallback(site: str, reason: str) -> None:
    try:
        FALLBACKS.labels(site if site in SITES else 'other', reason if reason in FALLBACK_REASONS else 'miss').inc()
    except Exception:
        pass


def decision(site: str, outcome: str, cohort: str = 'shadow') -> None:
    try:
        DECISIONS.labels(site if site in SITES else 'other', cohort if cohort in COHORTS else 'shadow', outcome).inc()
    except Exception:
        pass


# --- checking-site scope for the store flush ---------------------------------------------------
_STORE_SITE: ContextVar[str] = ContextVar('bpp_cert_store_site', default='store_intake')


@contextmanager
def post_intake_scope():
    """Declare that store flushes in this scope guard work that is past intake (L = 900 s)."""
    token, explicit = _STORE_SITE.set('store_post_intake'), _EXPLICIT.set(True)
    try:
        yield
    finally:
        _EXPLICIT.reset(explicit)
        _STORE_SITE.reset(token)


@contextmanager
def intake_scope():
    """Admission always checks at the intake lifetime, even inside a post-intake scope."""
    token, explicit = _STORE_SITE.set('store_intake'), _EXPLICIT.set(True)
    try:
        yield
    finally:
        _EXPLICIT.reset(explicit)
        _STORE_SITE.reset(token)


# Request origins whose store flushes only touch work already past intake.
# Exact route templates from database.firestore_read_origin; any other origin
# (including the batch worker's 'unset') checks at the intake lifetime.
POST_INTAKE_ORIGINS = frozenset(
    {
        'http:/v2/batch-pipeline/authorize-compute',
        'http:/v2/batch-pipeline/provider-stt/run',
        'http:/v2/enrichment/run',
    }
)
_EXPLICIT: ContextVar[bool] = ContextVar('bpp_cert_store_site_explicit', default=False)


def store_site() -> str:
    """The checking site of a store flush: explicit scope, then request origin, else intake."""
    if _EXPLICIT.get():
        return _STORE_SITE.get()
    try:
        from database.firestore_read_origin import current_read_origin

        if current_read_origin() in POST_INTAKE_ORIGINS:
            return 'store_post_intake'
    except Exception:
        pass
    return 'store_intake'


# --- global epoch -----------------------------------------------------------------------------
EPOCH_COLLECTION = 'batch_pipeline_privacy_global'
EPOCH_DOCUMENT = 'epoch'
EPOCH_FIELDS = frozenset({'value', 'seq', 'frozen', 'updated_at', 'reason'})
# Authority read from the epoch is served for at most this long after the read
# was SENT, so every process stops accepting under a superseded epoch within
# 60 s of the superseding write's commit (the drain's convergence bound).
EPOCH_CACHE_SECONDS = 60.0
EPOCH_UNREADABLE_SECONDS = 5.0
_epoch_lock = threading.Lock()


@dataclass(frozen=True)
class Epoch:
    """An installed, usable (unfrozen, well-formed) epoch."""

    value: str
    seq: int


@dataclass(frozen=True)
class _EpochEntry:
    sent: float  # monotonic time the read that produced this entry was sent
    expires: float  # monotonic: sent + TTL
    state: str
    seq: int | None
    value: str | None
    frozen: bool | None

    def usable(self, now: float) -> Epoch | None:
        if self.state == 'ok' and self.value is not None and self.seq is not None and now < self.expires:
            return Epoch(self.value, self.seq)
        return None


# database string -> the installed entry; and the highest seq this process ever installed.
_epochs: dict[str, _EpochEntry] = {}
_epoch_floors: dict[str, int] = {}
_EPOCH_STATES = ('ok', 'frozen', 'missing', 'malformed', 'unreadable', 'regressed', 'stale_read')
for _state in _EPOCH_STATES:
    EPOCH_STATE.labels(_state)
    EPOCH_FETCHES.labels(_state)


def _epoch_key(client) -> str | None:
    value = getattr(client, '_database_string', None)
    return value if isinstance(value, str) else None


def _parse_epoch(snapshot) -> tuple[str, int | None, str | None, bool | None]:
    """(state, seq, value, frozen) of one epoch read."""
    data = (snapshot.to_dict() or {}) if snapshot.exists else None
    if data is None:
        return 'missing', None, None, None
    value, seq, frozen = data.get('value'), data.get('seq'), data.get('frozen')
    if (
        isinstance(value, str)
        and 16 <= len(value) <= 64
        and type(seq) is int
        and seq >= 0
        and type(frozen) is bool
        and set(data) <= EPOCH_FIELDS
    ):
        return ('frozen' if frozen else 'ok'), seq, value, frozen
    return 'malformed', None, None, None


def _install(key: str, entry: _EpochEntry) -> str:
    """Install one read's result under ``_epoch_lock``; returns the state counted for it.

    A read sent before the installed one never replaces it (an in-flight refresh
    that returns after a newer read). A seq below the highest installed is never
    served: it is dropped when a newer read is installed, else it installs as
    ``regressed`` (accept nothing). An equal seq whose content differs is malformed.
    """
    current = _epochs.get(key)
    if current is not None and entry.sent <= current.sent:
        return 'stale_read'
    floor = _epoch_floors.get(key)
    if entry.seq is not None and floor is not None:
        if entry.seq < floor:
            entry = _EpochEntry(entry.sent, entry.sent + EPOCH_UNREADABLE_SECONDS, 'regressed', None, None, None)
        elif entry.seq == floor and current is not None and current.seq == floor:
            if (current.value, current.frozen) != (entry.value, entry.frozen):
                entry = _EpochEntry(entry.sent, entry.sent + EPOCH_UNREADABLE_SECONDS, 'malformed', None, None, None)
    if entry.seq is not None:
        _epoch_floors[key] = max(floor or 0, entry.seq)
    _epochs[key] = entry
    _export_epoch(key, entry)
    return entry.state


def global_epoch(client) -> Epoch | None:
    """The installed usable epoch, or None (missing, malformed, frozen, regressed or unreadable).

    None means: accept nothing and mint nothing. A failed read is served as
    None for 5 s and then read again; a last-known value is never served after
    a failed read, and never more than 60 s after the read that produced it was sent.
    """
    key = _epoch_key(client)
    if key is None:
        return None
    now = time.monotonic()
    with _epoch_lock:
        _prune_locked(now)
        cached = _epochs.get(key)
    if cached is not None and 0 <= now - cached.sent and now < cached.expires:
        return cached.usable(now)
    sent = time.monotonic()
    try:
        snapshot = client.collection(EPOCH_COLLECTION).document(EPOCH_DOCUMENT).get(timeout=2, retry=None)
        state, seq, value, frozen = _parse_epoch(snapshot)
    except Exception:
        state, seq, value, frozen = 'unreadable', None, None, None
    ttl = EPOCH_CACHE_SECONDS if state in ('ok', 'frozen') else EPOCH_UNREADABLE_SECONDS
    with _epoch_lock:
        counted = _install(key, _EpochEntry(sent, sent + ttl, state, seq, value, frozen))
        installed = _epochs.get(key)
        result = installed.usable(time.monotonic()) if installed is not None else None
    try:
        EPOCH_FETCHES.labels(counted).inc()
        if counted != 'stale_read':
            for name in _EPOCH_STATES:
                EPOCH_STATE.labels(name).set(1 if name == counted else 0)
    except Exception:
        pass
    return result


# --- fleet drain telemetry --------------------------------------------------------------------
INFLIGHT_KINDS = ('txn', 'external')


def process_labels() -> tuple[str, str, str]:
    """(service, revision, pod) of this process. ``pod`` is host:pid, unique per process."""
    service = os.getenv('K_SERVICE') or os.getenv('CLOUD_RUN_JOB') or os.getenv('DD_SERVICE') or 'unknown'
    # The serving artifact, as utils.rollout.runtime_percent.runtime_revision names it.
    revision = (
        os.getenv('K_REVISION')
        or os.getenv('ROLLOUT_POD_TEMPLATE_HASH')
        or os.getenv('OMI_BACKEND_RELEASE_SHA')
        or os.getenv('CLOUD_RUN_EXECUTION')
        or 'unknown'
    )
    host = os.getenv('HOSTNAME') or socket.gethostname() or 'unknown'
    return service, revision, f'{host}:{os.getpid()}'


EPOCH_SEEN = Gauge(
    'bpp_global_epoch_seen',
    'This process: the epoch seq it serves from its cache; the value is the unix time its authority expires',
    ['service', 'revision', 'pod', 'seq', 'frozen'],
    multiprocess_mode='liveall',
)
INFLIGHT = Gauge(
    'bpp_cert_inflight',
    'This process: attempts that accepted cached authority under epoch seq and have not ended',
    ['service', 'revision', 'pod', 'kind', 'seq'],
    multiprocess_mode='liveall',
)
_exported_epoch: dict[str, tuple[str, ...]] = {}
# (kind, seq) -> open attempts; the series of the current seq is always exported.
_inflight: dict[tuple[str, int], int] = {}
_exported_inflight: set[tuple[str, ...]] = set()


def _retire(gauge, labels: tuple[str, ...]) -> None:
    try:
        gauge.labels(*labels).set(0)  # multiprocess files keep a removed series; 0 marks it retired
        gauge.remove(*labels)
    except Exception:
        pass


def _export_epoch(key: str, entry: _EpochEntry) -> None:
    """Called under ``_epoch_lock`` after the cache changed, so it never runs ahead of the cache."""
    try:
        labels = (
            *process_labels(),
            str(entry.seq) if entry.state in ('ok', 'frozen') else 'none',
            ('true' if entry.frozen else 'false') if entry.state in ('ok', 'frozen') else 'none',
        )
        previous = _exported_epoch.get(key)
        initial = _exported_epoch.pop('', None)
        if initial is not None and initial != labels:
            _retire(EPOCH_SEEN, initial)
        expires = time.time() + max(0.0, entry.expires - time.monotonic()) if entry.state == 'ok' else 0.0
        EPOCH_SEEN.labels(*labels).set(expires if entry.state == 'ok' else 1.0)
        _exported_epoch[key] = labels
        if previous is not None and previous != labels:
            _retire(EPOCH_SEEN, previous)
        _export_inflight_locked()
    except Exception:
        pass


def _epoch_frozen(client) -> bool:
    """True when this process's cached global epoch entry is explicitly frozen."""
    key = _epoch_key(client)
    if key is None:
        return False
    with _epoch_lock:
        entry = _epochs.get(key)
    return entry is not None and entry.state == 'frozen'


def _current_seqs() -> set[int]:
    return {entry.seq for entry in _epochs.values() if entry.seq is not None}


def _export_inflight_locked() -> None:
    try:
        identity = process_labels()
        wanted: dict[tuple[str, ...], int] = {}
        for seq in _current_seqs():
            for kind in INFLIGHT_KINDS:
                wanted[(*identity, kind, str(seq))] = 0
        if not wanted:
            for kind in INFLIGHT_KINDS:
                wanted[(*identity, kind, 'none')] = 0
        for (kind, seq), count in _inflight.items():
            wanted[(*identity, kind, str(seq))] = count
        for labels, count in wanted.items():
            INFLIGHT.labels(*labels).set(count)
        for labels in _exported_inflight - set(wanted):
            _retire(INFLIGHT, labels)
        _exported_inflight.clear()
        _exported_inflight.update(wanted)
    except Exception:
        pass


def _acquire_locked(client, epoch: 'Epoch | None', kind: str) -> bool:
    """Count one acceptance under ``epoch`` iff it is still the installed usable epoch."""
    key = _epoch_key(client)
    if epoch is None or key is None:
        return False
    entry = _epochs.get(key)
    if entry is None or entry.usable(time.monotonic()) != epoch:
        return False
    _inflight[(kind, epoch.seq)] = _inflight.get((kind, epoch.seq), 0) + 1
    _export_inflight_locked()
    return True


def _release_locked(kind: str, seq: int) -> None:
    count = _inflight.get((kind, seq), 0) - 1
    if count > 0:
        _inflight[(kind, seq)] = count
    else:
        _inflight.pop((kind, seq), None)
    _export_inflight_locked()


def inflight(kind: str) -> int:
    """Open attempts of ``kind`` in this process (tests and the drain receipt)."""
    with _epoch_lock:
        _prune_locked(time.monotonic())
        return sum(count for (name, _seq), count in _inflight.items() if name == kind)


class ExternalHold:
    """One external call (STT vendor request, summary LLM) that accepted cached authority.

    Counted from acceptance until the scope that runs the call ends AND every
    tracked future finished, so a timed-out call whose worker is still running
    (and could still deliver a late result) stays counted. Release is idempotent.
    """

    def __init__(self, seq: int):
        self.seq = seq
        self._lock = threading.Lock()
        self._pending = 1  # the owning scope
        self._released = False
        self._closed = False

    @property
    def open(self) -> bool:
        return not self._released

    def track(self, future) -> None:
        with self._lock:
            if self._released:
                return
            self._pending += 1
        future.add_done_callback(lambda _future: self._done())

    def _done(self) -> None:
        with self._lock:
            self._pending -= 1
            release = self._pending == 0 and not self._released
            if release:
                self._released = True
        if release:
            with _epoch_lock:
                _release_locked('external', self.seq)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._done()


def _export_initial() -> None:
    """Every process that loads this module reports from start: no epoch, no authority."""
    with _epoch_lock:
        try:
            labels = (*process_labels(), 'none', 'none')
            EPOCH_SEEN.labels(*labels).set(1.0)
            _exported_epoch[''] = labels
            _export_inflight_locked()
        except Exception:
            pass


# --- evaluation and minting -------------------------------------------------------------------
@dataclass(frozen=True)
class Evaluation:
    site: str
    accepted: bool
    reason: str  # 'hit' or a fallback reason
    generation: int | None = None


def _server_seconds(value) -> float | None:
    if isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None:
        return value.timestamp()
    return None


def evaluate(client, owner: str, ids, expected_generation, snapshot, site: str, *, epoch: Epoch | None) -> Evaluation:
    """Decide whether the stored certificate may serve this check. Never raises."""
    try:
        lifetime, transactional = SITES[site]
    except KeyError:
        return Evaluation(site, False, 'ineligible')
    try:
        version = token_version(snapshot)
        data = snapshot.to_dict() or {}
        generation = data.get('generation', 0)
        read_at = _server_seconds(getattr(snapshot, 'read_time', None))
        if version is None or type(generation) is not int or read_at is None:
            return Evaluation(site, False, 'mismatch')
        if epoch is None:
            return Evaluation(site, False, 'epoch')
        ids = frozenset(ids)
        if len(ids) > storage.MAX_IDS:
            return Evaluation(site, False, 'scope')
        try:
            entry = storage.read_certificate(client, owner)
        except storage.Unavailable:
            return Evaluation(site, False, 'redis_down')
        if entry is None:
            return Evaluation(site, False, 'miss')
        if entry.epoch != epoch.value:
            return Evaluation(site, False, 'epoch')
        if entry.version != version or entry.generation != generation:
            return Evaluation(site, False, 'mismatch')
        if expected_generation is not None and expected_generation != entry.generation:
            return Evaluation(site, False, 'mismatch')
        if not storage.coverage(ids) <= entry.covered:
            return Evaluation(site, False, 'scope')
        margin = TRANSACTIONAL_MARGIN_SECONDS if transactional else PRECALL_MARGIN_SECONDS
        if read_at + margin > entry.issued_at + lifetime:
            return Evaluation(site, False, 'expired')
        return Evaluation(site, True, 'hit', entry.generation)
    except Exception:
        return Evaluation(site, False, 'redis_down')


def earliest_read_seconds(snapshots) -> float | None:
    """Server read time of the earliest read, or None when any read has no server time."""
    earliest = None
    for snapshot in snapshots:
        seconds = _server_seconds(getattr(snapshot, 'read_time', None))
        if seconds is None:
            return None
        earliest = seconds if earliest is None else min(earliest, seconds)
    return earliest


def mint(client, owner: str, site: str, *, verified, version, generation, issued_at, epoch) -> bool:
    """Store a certificate from a transactional live walk that allowed. Never raises."""
    try:
        if epoch is None:
            MINTS.labels(site, 'epoch').inc()
            return False
        if version is None or type(generation) is not int or issued_at is None:
            MINTS.labels(site, 'ineligible').inc()
            return False
        if len(verified) > storage.MAX_IDS:
            MINTS.labels(site, 'scope').inc()
            return False
        stored = storage.store_certificate(
            client,
            owner,
            storage.Certificate(issued_at, tuple(version), generation, storage.coverage(verified), epoch.value),
            ttl_seconds=POST_INTAKE_LIFETIME_SECONDS + 60,
        )
        MINTS.labels(site, 'stored' if stored else 'redis_down').inc()
        return stored
    except Exception:
        return False


# --- commit-boundary budget (attempt-local acceptance) ---------------------------------------
_ACCEPTED_MAX = 10_000
# Firestore transaction id -> (monotonic time the earliest accepting token read was sent, site, epoch seq).
# Guarded by ``_epoch_lock`` so an acceptance is counted atomically against the installed epoch.
_accepted: dict[bytes, tuple[float, str, int]] = {}
# Commits whose outcome is unknown: transaction id -> (server deadline on the monotonic clock, seq).
_ambiguous: dict[bytes, tuple[float, int]] = {}
# Errors after which the Commit certainly did not apply. Anything else (deadline,
# unavailable, internal, cancelled, transport) may have applied.
_DEFINITE_COMMIT_FAILURES = (
    google_errors.Aborted,
    google_errors.FailedPrecondition,
    google_errors.InvalidArgument,
    google_errors.AlreadyExists,
    google_errors.NotFound,
    google_errors.PermissionDenied,
    google_errors.Unauthenticated,
)


def transaction_id(transaction) -> bytes | None:
    value = getattr(transaction, '_id', None)
    return value if isinstance(value, bytes) and value else None


def can_accept_in(transaction) -> bool:
    """Only a begun read-write transaction can carry a certificate to its Commit."""
    return transaction_id(transaction) is not None and not getattr(transaction, '_read_only', False)


def _prune_locked(now: float) -> None:
    """End attempts past Firestore's server transaction lifetime: they can no longer commit."""
    for tid, (sent, _site, seq) in list(_accepted.items()):
        if now - sent > FIRESTORE_TRANSACTION_LIFETIME_SECONDS:
            del _accepted[tid]
            _release_locked('txn', seq)
    for tid, (deadline, seq) in list(_ambiguous.items()):
        if now > deadline:
            del _ambiguous[tid]
            _release_locked('txn', seq)


def register_acceptance(transaction, sent: float, site: str, client=None, epoch: Epoch | None = None) -> bool:
    """Record an accepting check on this transaction attempt; False means walk live.

    Counted in ``bpp_cert_inflight{kind="txn"}`` atomically with the check that
    ``epoch`` is still this process's installed usable epoch.
    """
    tid = transaction_id(transaction)
    if tid is None or getattr(transaction, '_read_only', False):
        return False
    now = time.monotonic()
    with _epoch_lock:
        _prune_locked(now)
        previous = _accepted.get(tid)
        if previous is not None:
            if epoch is None or previous[2] != epoch.seq:
                return False
            if sent < previous[0]:
                _accepted[tid] = (sent, site, previous[2])
            return True
        if len(_accepted) >= _ACCEPTED_MAX:
            return False
        if epoch is None or not _acquire_locked(client, epoch, 'txn'):
            return False
        _accepted[tid] = (sent, site, epoch.seq)
    return True


def _request_transaction(request) -> bytes | None:
    try:
        value = request.get('transaction') if isinstance(request, dict) else request.transaction
    except Exception:
        return None
    return value if isinstance(value, bytes) and value else None


def end_attempt(tid: bytes | None, error: BaseException | None = None) -> None:
    """End an accepted attempt at its Commit (``error`` is the RPC's) or Rollback. Never raises.

    A Commit whose outcome is unknown stays counted until its server deadline,
    even if the caller rolls back afterwards.
    """
    if tid is None:
        return
    try:
        with _epoch_lock:
            accepted = _accepted.pop(tid, None)
            if accepted is None:
                return
            sent, _site, seq = accepted
            if error is not None and not isinstance(error, _DEFINITE_COMMIT_FAILURES):
                _ambiguous[tid] = (sent + FIRESTORE_TRANSACTION_LIFETIME_SECONDS, seq)
                return
            _release_locked('txn', seq)
    except Exception:
        pass


def rollback_attempt(request, kwargs: dict) -> bytes | None:
    """The accepted attempt a Rollback ends, if any (``end_attempt`` it after the RPC)."""
    tid = _request_transaction(request if request is not None else kwargs)
    with _epoch_lock:
        return tid if tid in _accepted else None


def enforce_commit(request, kwargs: dict) -> bytes | None:
    """At the Commit RPC: abort a slow attempt, else bound the Commit and forbid resends.

    Raises ``Aborted`` so the SDK or the store's contention retry starts a new
    attempt, which reads a new token and re-evaluates the certificate. Returns
    the accepted attempt's id, which the caller must pass to ``end_attempt``
    with the RPC's outcome on every path.
    """
    tid = _request_transaction(request)
    if tid is None:
        return None
    with _epoch_lock:
        accepted = _accepted.get(tid)
    if accepted is None:
        return None
    sent, site, _seq = accepted
    if time.monotonic() - sent > COMMIT_BUDGET_SECONDS:
        end_attempt(tid)  # nothing is sent: this attempt certainly does not commit
        fallback(site, 'commit_budget')
        raise google_errors.Aborted('batch privacy certificate commit budget exceeded')
    timeout = kwargs.get('timeout')
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout > COMMIT_DEADLINE_SECONDS:
        kwargs['timeout'] = COMMIT_DEADLINE_SECONDS
    kwargs['retry'] = None
    return tid


# --- nontransactional pre-call checks ---------------------------------------------------------
# Owners whose pre-call and dispatch checks only observe: env `shadow`, and owners
# outside the serving uid cohort while `on`. They record what enforcement would
# have done and never block or change a provider call. Enforcement of these new
# checks is part of `on` and ramps with the `bpp_shared_owner_cache` cohort.
ENFORCING_OWNER_MODES = ('on', 'sample')
OBSERVED_POINTS = ('precall', 'dispatch')
OBSERVED_OUTCOMES = ('allow', 'would_deny', 'unavailable')
PRECALL_OBSERVED = Counter(
    'bpp_cert_precall_observed_total',
    'Observe-only pre-call and dispatch checks: what enforcement would have done',
    ['site', 'point', 'outcome'],
)
PRECALL_DISPATCH = Counter(
    'bpp_cert_precall_dispatch_total',
    'Outbound requests inside a pre-call scope, by whether the permit was fresh or checked again',
    ['site', 'result'],
)
for _site, (_lifetime, _transactional) in SITES.items():
    if not _transactional:
        for _point in OBSERVED_POINTS:
            for _outcome in OBSERVED_OUTCOMES:
                PRECALL_OBSERVED.labels(_site, _point, _outcome)
        for _result in ('fresh', 'rechecked', 'refused', 'after_close'):
            PRECALL_DISPATCH.labels(_site, _result)

# The permit whose scope is running. Every outbound httpx request (each attempt,
# library-internal retries included) checks it right before it is sent.
_DISPATCH: ContextVar['Permit | None'] = ContextVar('bpp_cert_dispatch_permit', default=None)
_IN_RECHECK: ContextVar[bool] = ContextVar('bpp_cert_in_recheck', default=False)


class _Worker:
    """The executor task a copied context runs: its permit and, once submitted, its future.

    ``hold`` is False for work declared to make no provider call (``bind_worker(hold=False)``):
    it never keeps the permit's holds, and any request it sends anyway walks live first.
    """

    __slots__ = ('permit', 'future', 'hold')

    def __init__(self, permit: 'Permit', hold: bool = True):
        self.permit = permit
        self.future: Any = None
        self.hold = hold

    def track(self, future) -> None:
        if not self.hold:
            return
        self.permit.track(future)
        self.future = future  # set after tracking: a worker counts as tracked only once it is


# Set inside a context copied for an executor task (``bind_worker``), never in the scope's own context.
_WORKER: ContextVar['_Worker | None'] = ContextVar('bpp_cert_worker', default=None)
# Cleanup that removes vendor copies is never held back by a privacy check.
DISPATCH_EXEMPT_METHODS = frozenset({'DELETE'})


def _dispatched(site: str | None, result: str) -> None:
    try:
        PRECALL_DISPATCH.labels(site or 'other', result).inc()
    except Exception:
        pass


def _observed(site: str, point: str, outcome: str) -> None:
    try:
        PRECALL_OBSERVED.labels(site, point, outcome).inc()
    except Exception:
        pass


class Permit:
    """A pre-call authorization. A request may be sent only while ``fresh()`` (monotonic).

    Use it as a context manager around the guarded work. Inside the scope every
    outbound httpx request (each vendor or model attempt, including the client
    library's own retries) calls ``at_dispatch`` right before it is sent: a
    permit past its 5 s window checks again first (one token read on a
    certificate hit). An enforcing permit that is refused never sends, latches
    the refusal, and raises it when the scope ends, even if a library wrapped or
    swallowed it. An observing permit (shadow) only records ``would_deny``.

    A certificate permit holds ``bpp_cert_inflight{kind="external"}`` until the
    scope ends and every tracked worker finished. Executor tasks submitted from
    the scope (``utils.executors.submit_with_context``) are tracked, so a caller
    that stops waiting at its request deadline does not end the count while the
    worker still has a model request open. Tasks marked
    ``utils.executor_marks.no_provider_call`` (exports that make no provider
    call: task-integration sync, user webhooks) are not tracked, so a
    slow tail never keeps the drain count past its cap; any request such a task
    sends under a certificate permit walks live first, scope open or not.

    After the scope ends, a worker that inherited the permit still dispatches
    through it. An observing permit records ``after_close`` and never reads or
    blocks. An enforcing permit keeps refusing once refused, and sends under
    cached authority only from a tracked, still-running worker while a hold is
    open; any other request walks live first (no certificate, nothing to hold).
    """

    def __init__(
        self,
        deadline: float,
        source: str,  # 'certificate', 'live', 'shadow' or 'off'
        hold: ExternalHold | None = None,
        *,
        site: str | None = None,
        check=None,
        enforce: bool = True,
    ):
        self.deadline = deadline
        self.source = source
        self.hold = hold
        self.site = site
        self.enforce = enforce
        self.denied: BaseException | None = None
        self.rechecks = 0
        self._check = check  # re-authorizes; None when there is nothing to check (off)
        self._holds: list[ExternalHold] = [hold] if hold is not None else []
        self._futures: list = []
        self._lock = threading.RLock()
        self._tokens: list = []
        self._closed = False

    def fresh(self) -> bool:
        return time.monotonic() <= self.deadline

    def track(self, future) -> None:
        """Keep the holds until ``future`` (worker running the call) finishes, even past a caller timeout."""
        with self._lock:
            # Finished workers need no later hold; dropping them bounds a long scope's list.
            self._futures = [pending for pending in self._futures if not pending.done()]
            self._futures.append(future)
            # Under the lock, so ``close`` cannot release a hold between this permit seeing it and the
            # hold counting the future (a done future releases inline: lock order permit -> hold -> epoch).
            for hold in self._holds:
                hold.track(future)

    def close(self) -> None:
        # Holds close under the permit lock, so a ``track`` either runs first (an open hold counts
        # its future) or after (it sees ``_closed`` and its worker's dispatch walks live). Lock
        # order permit -> hold -> epoch, as in ``track``; a hold never takes the permit lock.
        with self._lock:
            self._closed = True
            for hold in self._holds:
                hold.close()

    def _tracked_worker(self) -> bool:
        """This thread runs a worker this permit tracks, and that worker has not finished."""
        worker = _WORKER.get()
        return worker is not None and worker.permit is self and worker.future is not None and not worker.future.done()

    def _unheld_worker(self) -> bool:
        """This thread runs a task of this scope declared to make no provider call (never held)."""
        worker = _WORKER.get()
        return worker is not None and worker.permit is self and not worker.hold

    def _covered(self) -> bool:
        """A hold counts a request sent now from this thread under the current authority.

        Authority that is not a certificate needs no hold for the scope's own
        thread or tracked workers. An enforcing unheld task (``no_provider_call``)
        is never covered by the scope's hold, so every outbound request it sends
        checks the global epoch, walks live, and holds a per-request external
        count only while the request is in flight. After a certificate scope
        ends, only an open hold that tracks this still-running worker covers it.
        """
        if self.enforce and self._unheld_worker():
            return False
        if self.source != 'certificate':
            return True
        if not self._closed:
            return True
        return self._tracked_worker() and any(hold.open for hold in self._holds)

    def at_dispatch(self) -> ExternalHold | None:
        """Right before one outbound request. Raises (enforcing) when it must not be sent.

        Returns a per-request ``ExternalHold`` when the caller (an unheld task or
        an untracked post-close thread) owns its own hold for the duration of this
        single HTTP request; the dispatch hook closes it in ``finally``.
        """
        if self._check is None or _IN_RECHECK.get():
            return None
        with self._lock:
            if self._closed and not self.enforce:
                # Observing only: a worker that outlived the scope is recorded, never read for or blocked.
                _dispatched(self.site, 'after_close')
                return None
            if self.denied is not None:
                _dispatched(self.site, 'refused')
                raise self.denied
            fresh = self.fresh()
            if fresh and self._covered():
                _dispatched(self.site, 'fresh')
                return None
            if not fresh:
                fallback(self.site or 'other', 'precall_stale')
            # A renewed certificate hold is kept only by the open scope or a tracked worker;
            # anything else (an unheld task, an untracked thread after the scope) checks live
            # (refusing while the global epoch is frozen) and holds a per-request ExternalHold
            # only for the duration of this outbound HTTP call.
            unheld = self._unheld_worker()
            certificate = not unheld and (not self._closed or self._tracked_worker())
            token = _IN_RECHECK.set(True)
            try:
                if certificate:
                    renewed = self._check()
                else:
                    renewed = self._check(certificate=False, reason='unheld' if unheld else 'scope_ended')
            except Exception as error:
                # Only an enforcing check raises: refused or unverifiable authority sends nothing.
                self.denied = error
                _dispatched(self.site, 'refused')
                raise
            finally:
                _IN_RECHECK.reset(token)
            self.rechecks += 1
            _dispatched(self.site, 'rechecked')
            if not certificate:
                # Preserve scope_ended source transition without clobbering an open certificate scope
                # when a concurrent unheld task runs a per-request live check.
                if not unheld:
                    self.deadline, self.source, self.enforce = renewed.deadline, renewed.source, renewed.enforce
                return renewed.hold
            self.deadline, self.source, self.enforce = renewed.deadline, renewed.source, renewed.enforce
            if renewed.hold is not None:
                self._holds.append(renewed.hold)
                for future in self._futures:
                    if not future.done():
                        renewed.hold.track(future)
                if self._closed:
                    renewed.hold.close()  # no scope owns it: only the tracked workers keep it
            return None

    async def at_dispatch_async(self) -> ExternalHold | None:
        if self._check is None or _IN_RECHECK.get():
            return None
        if self.denied is not None or (self._closed and not self.enforce):
            return self.at_dispatch()  # raises the latched refusal, or records an observed late dispatch
        if self.fresh() and self._covered():
            _dispatched(self.site, 'fresh')
            return None
        from utils.executors import db_executor, run_blocking

        # If this coroutine is cancelled while the live walk runs in db_executor, close
        # any per-request ExternalHold the worker acquires so cancellation never strands it.
        cancel_lock = threading.Lock()
        cancelled = False
        acquired: list[ExternalHold] = []

        def run() -> ExternalHold | None:
            hold = self.at_dispatch()
            if hold is None:
                return None
            with cancel_lock:
                if cancelled:
                    hold.close()
                    return None
                acquired.append(hold)
                return hold

        try:
            return await run_blocking(db_executor, run)
        except BaseException:
            with cancel_lock:
                cancelled = True
                stray = acquired.pop() if acquired else None
            if stray is not None:
                stray.close()
            raise

    def __enter__(self) -> 'Permit':
        if self._check is not None:
            _install_dispatch_hook()
            self._tokens.append(_DISPATCH.set(self))
        return self

    def __exit__(self, _type, exc, _tb) -> None:
        if self._tokens:
            _DISPATCH.reset(self._tokens.pop())
        self.close()
        denied = self.denied
        if denied is not None and exc is not denied:
            # The library wrapped, retried around or swallowed the refusal: surface it.
            raise denied from exc


def bind_worker(ctx, *, hold: bool = True) -> '_Worker | None':
    """Before submitting an executor task that runs in ``ctx`` (a copy of the current context).

    Inside a permit scope, marks ``ctx`` as that permit's worker and returns the
    handle whose ``track(future)`` keeps the permit's holds until the task ends.
    ``hold=False`` declares a task that makes no provider call: ``track`` keeps
    nothing, and any request the task sends under a certificate walks live first.
    Outside a scope, returns None and changes nothing.
    """
    permit = _DISPATCH.get()
    if permit is None:
        return None
    worker = _Worker(permit, hold)
    ctx.run(_WORKER.set, worker)
    return worker


def _dispatch_permit(request) -> 'Permit | None':
    permit = _DISPATCH.get()
    if permit is None or getattr(request, 'method', '').upper() in DISPATCH_EXEMPT_METHODS:
        return None
    return permit


_hook_lock = threading.Lock()


def _install_dispatch_hook() -> None:
    """Route every httpx send through the scope's permit. Installed on first use (never in off)."""
    import httpx

    if getattr(httpx.Client.send, '_omi_bpp_dispatch', False):
        return
    with _hook_lock:
        if getattr(httpx.Client.send, '_omi_bpp_dispatch', False):
            return
        sync_send, async_send = httpx.Client.send, httpx.AsyncClient.send

        def send(self, request, *args, **kwargs):
            permit = _dispatch_permit(request)
            hold = permit.at_dispatch() if permit is not None else None
            try:
                return sync_send(self, request, *args, **kwargs)
            finally:
                if hold is not None:
                    hold.close()

        async def asend(self, request, *args, **kwargs):
            permit = _dispatch_permit(request)
            hold = await permit.at_dispatch_async() if permit is not None else None
            try:
                return await async_send(self, request, *args, **kwargs)
            finally:
                if hold is not None:
                    hold.close()

        for wrapper, original in ((send, sync_send), (asend, async_send)):
            wrapper.__wrapped__ = original  # type: ignore[attr-defined]
            wrapper._omi_bpp_dispatch = True  # type: ignore[attr-defined]
        httpx.AsyncClient.send = asend  # type: ignore[method-assign]
        httpx.Client.send = send  # type: ignore[method-assign]


def authorize_precall(
    client: Any,
    uid: str,
    conversation_ids,
    site: str,
    *,
    expected_generation=None,
    point: str = 'precall',
    certificate: bool = True,
    reason: str = 'scope_ended',
) -> Permit:
    """Check privacy right before a provider call (STT vendor request, summary LLM).

    ``client`` is a Firestore client or a zero-argument factory for one.

    Off: unchanged behaviour (callers keep their existing checks; this returns
    without reading). Observing owners (env shadow, or outside the serving
    cohort while on): the live walk and the certificate are compared, the
    result is recorded, and nothing raises or changes. Enforcing owners (the
    serving cohort and its sample while on): a certificate hit costs one token
    read; any fallback walks live (nontransactional walks never mint); raises
    ``BatchPrivacyBlocked`` when the authority refuses. The returned permit
    checks again at every outbound request once it is older than 5 s.
    ``certificate=False`` walks live without reading a certificate (a dispatch
    no hold would count: after the scope ended, or from an unheld task), counted
    as fallback ``reason``.
    """
    current = owner_mode(uid)
    if current == 'off' or site not in SITES or SITES[site][1]:
        return Permit(float('inf'), 'off', site=site)
    ids = tuple(value for value in conversation_ids if value)
    enforce = current in ENFORCING_OWNER_MODES
    if not enforce:
        try:
            resolved = client() if callable(client) else client
            permit = _authorize(
                resolved, uid, ids, site, current, expected_generation, certificate=certificate, reason=reason
            )
        except Exception as error:
            from database.batch_pipeline_privacy import BatchPrivacyBlocked

            _observed(site, point, 'would_deny' if isinstance(error, BatchPrivacyBlocked) else 'unavailable')
            deadline = time.monotonic() + PRECALL_MARGIN_SECONDS
        else:
            _observed(site, point, 'allow')
            deadline = permit.deadline
            client = resolved
        return Permit(
            deadline,
            'shadow',
            site=site,
            enforce=False,
            check=lambda certificate=True, reason='scope_ended': authorize_precall(
                client,
                uid,
                ids,
                site,
                expected_generation=expected_generation,
                point='dispatch',
                certificate=certificate,
                reason=reason,
            ),
        )
    if callable(client):
        client = client()  # a client factory: built only when the check reads
    return _authorize(
        client,
        uid,
        ids,
        site,
        current,
        expected_generation,
        certificate=certificate,
        reason=reason,
        check=lambda certificate=True, reason='scope_ended': authorize_precall(
            client,
            uid,
            ids,
            site,
            expected_generation=expected_generation,
            point='dispatch',
            certificate=certificate,
            reason=reason,
        ),
    )


def _authorize(
    client: Any,
    uid: str,
    ids: tuple[str, ...],
    site: str,
    current: str,
    expected_generation,
    *,
    check=None,
    certificate: bool = True,
    reason: str = 'scope_ended',
) -> Permit:
    from database.batch_pipeline_privacy import (
        BatchPrivacyBlocked,
        PRIVACY_COLLECTION,
        assert_batch_write_allowed,
        privacy_owner_key,
    )
    from database import privacy_check_metrics as metrics

    owner = privacy_owner_key(uid)
    evaluation = Evaluation(site, False, 'redis_down' if certificate else reason)
    epoch = None
    sent = time.monotonic()
    if certificate and storage.available(client):
        snapshot = metrics.read_snapshot(
            'batch', client.collection(PRIVACY_COLLECTION).document(owner), timeout=2, retry=None
        )
        epoch = global_epoch(client)
        evaluation = evaluate(client, owner, ids, expected_generation, snapshot, site, epoch=epoch)
    if current == 'on' and evaluation.accepted:
        with _epoch_lock:
            acquired = epoch is not None and _acquire_locked(client, epoch, 'external')
            hold = ExternalHold(epoch.seq) if acquired and epoch is not None else None
        if hold is not None:
            HITS.labels(site, 'on').inc()
            metrics.decision('batch')
            return Permit(sent + PRECALL_MARGIN_SECONDS, 'certificate', hold, site=site, check=check)
        # The epoch changed between the evaluation and the acceptance: walk live.
        evaluation = Evaluation(site, False, 'epoch')
    if not evaluation.accepted:
        fallback(site, evaluation.reason)
    else:
        HITS.labels(site, current).inc()
    if not certificate and current == 'on':
        # Enforcing unheld/post-close dispatches require an active global epoch before
        # walking and must hold a per-request external count while sending; if the epoch
        # is frozen, missing, malformed, regressed, or unreadable, refuse fail-closed.
        epoch = global_epoch(client)
        if epoch is None:
            raise BatchPrivacyBlocked('privacy_epoch_frozen' if _epoch_frozen(client) else 'privacy_epoch_unavailable')
    live_sent = time.monotonic()
    try:
        assert_batch_write_allowed(
            client,
            None,
            uid,
            conversation_ids=ids,
            expected_generation=expected_generation,
            allow_token_mint=False,
        )
    except BatchPrivacyBlocked:
        # A serving ('on') owner's fallback walk is not a comparison: only the
        # shadow and sample cohorts count, as at the transactional sites.
        if current in COHORTS:
            decision(site, 'cert_allow_full_deny' if evaluation.accepted else 'agree', current)
        raise
    if current in COHORTS:
        decision(site, 'agree', current)
    request_hold = None
    if not certificate and current == 'on':
        # Revalidate the global epoch after the live walk so a rotation, expiry or
        # freeze during the walk never lets an enforcing export proceed uncounted.
        for _ in range(2):
            current_epoch = global_epoch(client)
            if current_epoch is None:
                break
            with _epoch_lock:
                acquired = _acquire_locked(client, current_epoch, 'external')
                request_hold = ExternalHold(current_epoch.seq) if acquired else None
            if request_hold is not None:
                break
        if request_hold is None:
            raise BatchPrivacyBlocked('privacy_epoch_frozen' if _epoch_frozen(client) else 'privacy_epoch_unavailable')
    return Permit(live_sent + PRECALL_MARGIN_SECONDS, 'live', request_hold, site=site, check=check)


def ensure_precall(client: Any, uid: str, conversation_ids, site: str, permit: Permit | None, **kwargs) -> Permit:
    """Return ``permit`` if the call can still start inside its window, else check again.

    A stale permit's hold ends here: its call never started.
    """
    if permit is not None and permit.fresh():
        return permit
    if permit is not None:
        fallback(site, 'precall_stale')
        permit.close()
    return authorize_precall(client, uid, conversation_ids, site, **kwargs)


def precall_for_item(store: Any, item: Any, permit: Permit | None = None) -> Permit:
    """STT vendor pre-call for one batch work item (``provider_stt``). Off: no read."""
    client = getattr(store, 'client', None)
    if client is None and mode() != 'off':
        from database._client import get_data_plane_firestore_client

        client = get_data_plane_firestore_client()
    return ensure_precall(
        client,
        item.owner_id,
        (item.conversation_id, item.capture_source_conversation_id),
        'stt_precall',
        permit,
        expected_generation=item.privacy_generation,
    )


_export_initial()
