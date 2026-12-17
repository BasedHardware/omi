"""Process-local NOT_FOUND hints certified by a transaction's WQ26 token.

Writers rotate the token in the same Commit. The reader enrolls both its
server revision and the shared kill switch in the transaction conflict set.
No positive snapshots or authorization decisions are cached here.
"""

from datetime import datetime
import logging
import threading

from config.firestore_read_levers import lever_percent
from database.privacy_ttl_cache import BoundedTTLCache, KILL_COLLECTION, KILL_DOCUMENT, is_missing
from database import privacy_check_metrics as metrics

logger = logging.getLogger(__name__)
LOOKUPS = BoundedTTLCache()
TRIPPED = threading.Event()
_SWITCH = 'privacy_negative_lookup_cache'


class _NotFound:
    exists = False

    def to_dict(self):
        return None


_NOT_FOUND = _NotFound()


def _switch(client):
    return client.collection(KILL_COLLECTION).document(_SWITCH)


def _decision_switch(client):
    return client.collection(KILL_COLLECTION).document(KILL_DOCUMENT)


def _write_disabled(ref):
    # The update is idempotent even if only its acknowledgement was lost.
    for _ in range(2):
        try:
            ref.set({'disabled': True}, merge=True, timeout=1, retry=None)
        except Exception:
            continue
        return True
    return False


def trip(client, cause):
    # Latch before any IO or telemetry. Never stage this on the authorizing
    # transaction: a live denial normally rolls that transaction back.
    TRIPPED.set()
    # Trip both the negative-lookup switch and the shared privacy decision
    # kill switch so owner/generation memos and certificates also stop on
    # every replica across the same Firestore plane.
    negative_ok = _write_disabled(_switch(client))
    decision_ok = _write_disabled(_decision_switch(client))
    if negative_ok and decision_ok:
        metrics.negative_lookup('other', 'shadow', 'guard_trip')
        logger.error('privacy negative lookup disabled cause=%s rollback=0/0', cause)
        return
    metrics.negative_lookup('other', 'shadow', 'guard_unconfirmed')
    logger.error('privacy negative lookup kill unconfirmed cause=%s rollback=0/0', cause)


def compare_decision(client, family, live, candidate, **evidence):
    # The owner and non-batch shadows can run outside the negative cohort.
    # Once any fraction is active their disagreement stops the entire plane.
    if live != candidate and lever_percent(_SWITCH) > 0:
        trip(client, 'decision_mismatch')
    metrics.compare(family, live, candidate, **evidence)


class LookupWalk:
    """One transaction walk. Never share permission across walks or retries."""

    def __init__(self, client, uid, version, live_read, *, shadow):
        self.client = client
        self.uid = uid
        self.version = version
        self.live_read = live_read
        self.shadow = shadow
        self.mode = 'shadow' if shadow else 'enforce'
        self.armed_at = None
        self.used = False
        self.bypass = TRIPPED.is_set()
        try:
            self.started = LOOKUPS.clock()
        except Exception:
            self._fault()

    def _fault(self):
        self.bypass = True
        TRIPPED.set()
        metrics.negative_lookup('other', self.mode, 'guard_fault')
        logger.error('privacy negative lookup cache fault, using live reads rollback=0/0')

    def _permitted(self, observed):
        if self.armed_at is None:
            # Pay once, only on a prospective enforced hit. Missing or
            # malformed permission never means enabled. A new switch revision
            # also invalidates hints predating a rollback and re-arm.
            switch = self.live_read(_switch(self.client))
            if not switch.exists or (switch.to_dict() or {}).get('disabled') is not False:
                self.bypass = True
                metrics.negative_lookup('other', self.mode, 'guard_disabled')
                return False
            self.armed_at = switch.update_time
        return self.armed_at < observed and not TRIPPED.is_set()

    def read(self, reference, collection):
        if self.bypass or TRIPPED.is_set():
            return self.live_read(reference)
        if self.version is None:
            metrics.negative_lookup(collection, self.mode, 'miss')
            return self.live_read(reference)
        try:
            key = (self.client, self.uid, reference.path)
            cached, _age = LOOKUPS.get(key)
            hit = not is_missing(cached) and cached[0] == self.version
            if hit and not self.shadow:
                if self._permitted(cached[1]):
                    self.used = True
                    metrics.negative_lookup(collection, self.mode, 'hit')
                    return _NOT_FOUND
                hit = False
        except Exception:
            self._fault()
            return self.live_read(reference)

        # A failed live read is never retried as a cache fallback or counted
        # as a completed shadow comparison.
        snapshot = self.live_read(reference)
        if hit and snapshot.exists:
            trip(self.client, 'negative_mismatch')
            metrics.negative_lookup(collection, self.mode, 'mismatch')
        metrics.negative_lookup(collection, self.mode, 'hit' if hit else 'miss')
        try:
            if snapshot.exists:
                LOOKUPS.forget(key)
            elif not self.bypass and not TRIPPED.is_set() and isinstance(snapshot.read_time, datetime):
                LOOKUPS.put(key, (self.version, snapshot.read_time), started=self.started)
        except Exception:
            self._fault()
        return snapshot
