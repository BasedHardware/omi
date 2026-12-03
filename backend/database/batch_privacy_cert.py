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
"""

# LIFECYCLE: permanent

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
import hashlib
import logging
import os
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
_EPOCH_STATES = ('ok', 'frozen', 'missing', 'malformed', 'unreadable')
for _state in _EPOCH_STATES:
    EPOCH_STATE.labels(_state)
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
EPOCH_CACHE_SECONDS = 60.0
EPOCH_UNREADABLE_SECONDS = 5.0
_epoch_lock = threading.Lock()
# database string -> (monotonic fetch time, value or None, state)
_epochs: dict[str, tuple[float, str | None, str]] = {}


def _epoch_key(client) -> str | None:
    value = getattr(client, '_database_string', None)
    return value if isinstance(value, str) else None


def global_epoch(client) -> str | None:
    """The current usable epoch value, or None (missing, malformed, frozen or unreadable).

    None means: accept nothing and mint nothing. An unreadable document is
    treated as frozen for 5 s and then read again; a last-known value is never
    served after a failed read, and never past 60 s.
    """
    key = _epoch_key(client)
    if key is None:
        return None
    now = time.monotonic()
    with _epoch_lock:
        cached = _epochs.get(key)
    if cached is not None:
        fetched, value, state = cached
        ttl = EPOCH_UNREADABLE_SECONDS if state == 'unreadable' else EPOCH_CACHE_SECONDS
        if 0 <= now - fetched < ttl:
            return value
    try:
        snapshot = client.collection(EPOCH_COLLECTION).document(EPOCH_DOCUMENT).get(timeout=2, retry=None)
        data = (snapshot.to_dict() or {}) if snapshot.exists else None
        if data is None:
            state, value = 'missing', None
        elif (
            isinstance(data.get('value'), str)
            and 16 <= len(data['value']) <= 64
            and type(data.get('frozen')) is bool
            and set(data) <= {'value', 'frozen', 'updated_at', 'reason'}
        ):
            state = 'frozen' if data['frozen'] else 'ok'
            value = None if data['frozen'] else data['value']
        else:
            state, value = 'malformed', None
    except Exception:
        state, value = 'unreadable', None
    try:
        EPOCH_FETCHES.labels(state).inc()
        for name in _EPOCH_STATES:
            EPOCH_STATE.labels(name).set(1 if name == state else 0)
    except Exception:
        pass
    with _epoch_lock:
        _epochs[key] = (now, value, state)
    return value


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


def evaluate(client, owner: str, ids, expected_generation, snapshot, site: str, *, epoch: str | None) -> Evaluation:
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
        if entry.epoch != epoch:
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
            storage.Certificate(issued_at, tuple(version), generation, storage.coverage(verified), epoch),
            ttl_seconds=POST_INTAKE_LIFETIME_SECONDS + 60,
        )
        MINTS.labels(site, 'stored' if stored else 'redis_down').inc()
        return stored
    except Exception:
        return False


# --- commit-boundary budget (attempt-local acceptance) ---------------------------------------
_ACCEPTED_MAX = 10_000
_ACCEPTED_PRUNE_SECONDS = 300.0
_accepted_lock = threading.Lock()
# Firestore transaction id -> monotonic time the earliest accepting token read was sent.
_accepted: dict[bytes, tuple[float, str]] = {}


def transaction_id(transaction) -> bytes | None:
    value = getattr(transaction, '_id', None)
    return value if isinstance(value, bytes) and value else None


def can_accept_in(transaction) -> bool:
    """Only a begun read-write transaction can carry a certificate to its Commit."""
    return transaction_id(transaction) is not None and not getattr(transaction, '_read_only', False)


def register_acceptance(transaction, sent: float, site: str) -> bool:
    """Record an accepting check on this transaction attempt; False means walk live."""
    tid = transaction_id(transaction)
    if tid is None or getattr(transaction, '_read_only', False):
        return False
    now = time.monotonic()
    with _accepted_lock:
        if len(_accepted) >= _ACCEPTED_MAX:
            for key, (started, _site) in list(_accepted.items()):
                if now - started > _ACCEPTED_PRUNE_SECONDS:
                    _accepted.pop(key, None)
            if len(_accepted) >= _ACCEPTED_MAX:
                return False
        previous = _accepted.get(tid)
        if previous is None or sent < previous[0]:
            _accepted[tid] = (sent, site)
    return True


def _request_transaction(request) -> bytes | None:
    try:
        value = request.get('transaction') if isinstance(request, dict) else request.transaction
    except Exception:
        return None
    return value if isinstance(value, bytes) and value else None


def enforce_commit(request, kwargs: dict) -> None:
    """At the Commit RPC: abort a slow attempt, else bound the Commit and forbid resends.

    Raises ``Aborted`` so the SDK or the store's contention retry starts a new
    attempt, which reads a new token and re-evaluates the certificate.
    """
    tid = _request_transaction(request)
    if tid is None:
        return
    with _accepted_lock:
        accepted = _accepted.pop(tid, None)
    if accepted is None:
        return
    sent, site = accepted
    if time.monotonic() - sent > COMMIT_BUDGET_SECONDS:
        fallback(site, 'commit_budget')
        raise google_errors.Aborted('batch privacy certificate commit budget exceeded')
    timeout = kwargs.get('timeout')
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout > COMMIT_DEADLINE_SECONDS:
        kwargs['timeout'] = COMMIT_DEADLINE_SECONDS
    kwargs['retry'] = None


# --- nontransactional pre-call checks ---------------------------------------------------------
@dataclass(frozen=True)
class Permit:
    """A pre-call authorization. The guarded call must start before ``deadline`` (monotonic)."""

    deadline: float
    source: str  # 'certificate' or 'live'

    def fresh(self) -> bool:
        return time.monotonic() <= self.deadline


def authorize_precall(client: Any, uid: str, conversation_ids, site: str, *, expected_generation=None) -> Permit:
    """Check privacy right before a provider call (STT vendor request, summary LLM).

    Off: unchanged behaviour (callers keep their existing checks; this returns
    without reading). Shadow: the live walk decides and the certificate is
    compared. On: a certificate hit costs one token read; any fallback walks
    live (nontransactional walks never mint). Raises ``BatchPrivacyBlocked``
    when the authority refuses. Retries must call this again.
    """
    from database.batch_pipeline_privacy import (
        BatchPrivacyBlocked,
        PRIVACY_COLLECTION,
        assert_batch_write_allowed,
        privacy_owner_key,
    )
    from database import privacy_check_metrics as metrics

    current = owner_mode(uid)
    if current == 'off' or site not in SITES or SITES[site][1]:
        return Permit(float('inf'), 'off')
    ids = tuple(value for value in conversation_ids if value)
    owner = privacy_owner_key(uid)
    evaluation = Evaluation(site, False, 'redis_down')
    sent = time.monotonic()
    if storage.available(client):
        snapshot = metrics.read_snapshot(
            'batch', client.collection(PRIVACY_COLLECTION).document(owner), timeout=2, retry=None
        )
        evaluation = evaluate(client, owner, ids, expected_generation, snapshot, site, epoch=global_epoch(client))
    if current == 'on' and evaluation.accepted:
        HITS.labels(site, 'on').inc()
        metrics.decision('batch')
        return Permit(sent + PRECALL_MARGIN_SECONDS, 'certificate')
    if not evaluation.accepted:
        fallback(site, evaluation.reason)
    else:
        HITS.labels(site, current).inc()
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
        decision(site, 'cert_allow_full_deny' if evaluation.accepted else 'agree', current)
        raise
    decision(site, 'agree', current)
    return Permit(live_sent + PRECALL_MARGIN_SECONDS, 'live')


def ensure_precall(client: Any, uid: str, conversation_ids, site: str, permit: Permit | None, **kwargs) -> Permit:
    """Return ``permit`` if the call can still start inside its window, else check again."""
    if permit is not None and permit.fresh():
        return permit
    if permit is not None:
        fallback(site, 'precall_stale')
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
