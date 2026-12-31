"""Per-owner phrase-boost vocabularies piggybacked on ``/authorize-compute`` (SCA-9157 PR 2).

Only a worker whose Parakeet phrase boosting is armed asks for them, with the
``X-Omi-Phrase-Vocabulary: 1`` header. Without the header this module does no
read at all, so ``BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED=false`` on the
worker pool also means zero Firestore cost here.

Owner cohort: only owners the flag store rule ``batch_parakeet_phrase_boost`` admits
are loaded. Every other allowed owner gets the empty entry at once, with no read and
whatever the remaining budget, so the worker forgets any phrases it held: arming the
worker pool boosts nobody until the rule admits someone, and deactivating the rule
unboosts everyone at the flag store refresh (15 s answer, store snapshot up to 60 s).
No rule, an inactive rule, an unreadable store, or an owner this process has not yet
learned (the first check on the event loop) reads as outside.

Spend decisions never wait on a vocabulary:
- Loads run on ``batch_vocabulary_executor`` (4 workers), never on ``db_executor``.
- Each owner is loaded at most once at a time per process, and at most
  ``MAX_INFLIGHT`` loads run at once; past that a miss is skipped.
- After every decision is final, ``authorize`` waits at most ``WAIT_SECONDS`` (never past its deadline)
  for the owners it allowed. A slow or failed load omits that owner; the worker
  then decodes it unboosted.

Firestore reads: a load reads the explicit and learned terms and People names
(``include_memory=False``; about 3 documents, People served from the shared
Redis seed). Its result is shared across pods in Redis for ``SHARED_TTL_SECONDS``
and kept in-process for ``LOCAL_TTL_SECONDS``, so one owner costs at most one
load per ``SHARED_TTL_SECONDS`` fleet-wide. ``outcome=loaded`` counts loads, not reads: each is 3
document reads, plus up to 200 People reads when the shared People seed (6 h) has expired.

An opted-in response always carries ``vocabularies`` (possibly empty), so a worker can tell
"no entry yet" (keep its last) from a server without this field (forget the owners it allowed).
"""

import asyncio
from collections import OrderedDict
import hashlib
import logging
import time
from typing import Any, Iterable

from prometheus_client import Counter

from config import reliability_experiments
from database import redis_db
from utils.executors import batch_vocabulary_executor
from utils.llm.known_spellings import user_vocabulary
from utils.observability.firestore_request_reads import (
    RequestReadTrace,
    bind_request_read_trace,
    reset_request_read_trace,
)

logger = logging.getLogger(__name__)

HEADER = 'x-omi-phrase-vocabulary'
# The worker's tree limits (diarizer.batch_pipeline_phrase_boost): 100 phrases.
MAX_PHRASES = 100
# A response carries at most this many owners; the worker sends four leases a call.
MAX_OWNERS = 8
LOCAL_TTL_SECONDS = 60.0
LOCAL_MAX_OWNERS = 4096
SHARED_TTL_SECONDS = 900
FAILURE_TTL_SECONDS = 60.0
WAIT_SECONDS = 0.25
MAX_INFLIGHT = 4
_SHARED_PREFIX = 'batch_phrase_vocabulary:v1:'

VOCABULARY_READS = Counter(
    'omi_batch_pipeline_admission_vocabulary_reads_total', 'Firestore SDK reads for vocabulary loads including failures'
)
VOCABULARY = Counter(
    'omi_batch_pipeline_admission_vocabulary_total',
    'Phrase-boost vocabularies on /authorize-compute: outside_cohort (empty, no read), served, pending, skipped; '
    'loads: shared (Redis), loaded (Firestore), failed',
    ['outcome'],
)


for _outcome in ('loaded', 'failed'):
    VOCABULARY.labels(_outcome)


def entry(phrases: Iterable[object]) -> dict[str, Any]:
    """The wire entry: at most MAX_PHRASES phrases and a content hash ('' and [] when empty)."""
    kept = [phrase for phrase in phrases if isinstance(phrase, str) and phrase][:MAX_PHRASES]
    if not kept:
        return {'hash': '', 'phrases': []}
    digest = hashlib.sha256('\n'.join(kept).encode()).hexdigest()[:16]
    return {'hash': digest, 'phrases': kept}


def _valid(value: object) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get('hash'), str)
        and isinstance(value.get('phrases'), list)
        and len(value['phrases']) <= MAX_PHRASES
        and all(isinstance(phrase, str) for phrase in value['phrases'])
    )


def admitted(uid: str) -> bool:
    """Whether the cohort rule admits ``uid``; never reads inline on the event loop and never raises."""
    return reliability_experiments.enabled(reliability_experiments.PARAKEET_PHRASE_BOOST_FLAG_KEY, uid)


def load(uid: str) -> dict[str, Any]:
    """Blocking: the shared Redis entry, else one vocabulary read stored for every pod."""
    path = _SHARED_PREFIX + uid
    cached = redis_db.get_generic_cache(path)
    if isinstance(cached, dict) and _valid(cached):
        VOCABULARY.labels('shared').inc()
        return cached
    # Strict: a failed source raises into the 60 s failure path; only a complete read is cached as truth.
    trace = RequestReadTrace()
    token = bind_request_read_trace(trace)
    try:
        vocabulary = user_vocabulary(
            uid, None, component='firestore_read', shared_seed=True, include_memory=False, strict=True
        )
    finally:
        reset_request_read_trace(token)
        with trace.lock:
            trace.closed = True
            VOCABULARY_READS.inc(trace.reads)
    value = entry(vocabulary.terms())
    redis_db.set_generic_cache(path, value, SHARED_TTL_SECONDS)
    VOCABULARY.labels('loaded').inc()
    return value


class VocabularyCache:
    """Process-local, bounded, TTL cache of wire entries with deduplicated background loads."""

    def __init__(self, loader=load, *, executor=None, clock=time.monotonic, admits=admitted):
        self._loader = loader
        self._admits = admits
        self._executor = executor or batch_vocabulary_executor
        self._clock = clock
        # uid -> (expires_at, entry or None for a recent failure)
        self._local: OrderedDict[str, tuple[float, dict[str, Any] | None]] = OrderedDict()
        self._inflight: dict[str, asyncio.Future] = {}

    def _cached(self, uid: str) -> tuple[bool, dict[str, Any] | None]:
        row = self._local.get(uid)
        if row is None:
            return False, None
        if row[0] <= self._clock():
            del self._local[uid]
            return False, None
        self._local.move_to_end(uid)
        return True, row[1]

    def _store(self, uid: str, value: dict[str, Any] | None) -> None:
        ttl = LOCAL_TTL_SECONDS if value is not None else FAILURE_TTL_SECONDS
        self._local[uid] = (self._clock() + ttl, value)
        self._local.move_to_end(uid)
        while len(self._local) > LOCAL_MAX_OWNERS:
            self._local.popitem(last=False)

    def prefetch(self, owners: Iterable[str]) -> None:
        """Start loads for cohort owners not cached; never blocks and never raises."""
        try:
            loop = asyncio.get_running_loop()
            for uid in owners:
                if uid in self._inflight or not self._admits(uid) or self._cached(uid)[0]:
                    continue
                if len(self._inflight) >= MAX_INFLIGHT:
                    VOCABULARY.labels('skipped').inc()
                    continue
                future = loop.run_in_executor(self._executor, self._loader, uid)
                self._inflight[uid] = future
                future.add_done_callback(lambda done, uid=uid: self._finish(uid, done))
        except Exception as error:
            logger.warning('event=batch_admission_vocabulary_prefetch_failed exception_type=%s', type(error).__name__)

    def _finish(self, uid: str, future: asyncio.Future) -> None:
        self._inflight.pop(uid, None)
        error = future.exception() if not future.cancelled() else None
        value = None if future.cancelled() or error is not None else future.result()
        if value is None or not _valid(value):
            VOCABULARY.labels('failed').inc()
            if error is not None:
                logger.warning('event=batch_admission_vocabulary_failed exception_type=%s', type(error).__name__)
            value = None
        self._store(uid, value)

    async def lookup(self, owners: Iterable[str], *, budget: float) -> dict[str, dict[str, Any]]:
        """The empty entry for owners outside the cohort, else entries cached or loaded within
        min(WAIT_SECONDS, budget); never raises."""
        out: dict[str, dict[str, Any]] = {}
        try:
            wait = min(WAIT_SECONDS, budget)
            wanted = []
            for uid in list(dict.fromkeys(owners))[:MAX_OWNERS]:
                if self._admits(uid):
                    wanted.append(uid)
                else:
                    # Sent, never omitted: an omitted owner keeps the phrases the worker last had.
                    VOCABULARY.labels('outside_cohort').inc()
                    out[uid] = entry(())
            self.prefetch(wanted)
            pending = [self._inflight[uid] for uid in wanted if uid in self._inflight]
            if pending and wait > 0:
                await asyncio.wait(pending, timeout=wait)
            for uid in wanted:
                hit, value = self._cached(uid)
                if hit and value is not None:
                    VOCABULARY.labels('served').inc()
                    out[uid] = value
                elif uid in self._inflight:
                    VOCABULARY.labels('pending').inc()
            return out
        except Exception as error:
            logger.warning('event=batch_admission_vocabulary_lookup_failed exception_type=%s', type(error).__name__)
            return {uid: value for uid, value in out.items() if not value['phrases']}


CACHE = VocabularyCache()


def requested(headers) -> bool:
    return (headers.get(HEADER) or '').strip() == '1'
