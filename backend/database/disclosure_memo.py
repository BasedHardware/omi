"""A signed negative hint for one disclosure pass. Only Firestore can certify a hit."""

from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
import time

from prometheus_client import Counter

from config.firestore_read_levers import lever_enabled
from database import batch_privacy_attempt, disclosure_redis
from database._client import get_firestore_client
from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key
from utils.observability.fallback import record_fallback

OUTCOMES = Counter('omi_disclosure_memo_total', 'Disclosure memo lookups', ['probe', 'outcome'])
SHADOW = Counter('omi_disclosure_memo_shadow_total', 'Disclosure memo compared with live probes', ['probe', 'outcome'])
MAX_BYTES = 20 * 1024
TTL = 60
CLOCK_MARGIN = 5
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _fenced():
    return {'deleted_spans', 'send_blocked_spans'}.issubset(batch_privacy_attempt.CONVERSATION_AUTHORITY_FIELDS)


def mode(uid):
    if lever_enabled('disclosure_memo_shadow', uid):
        return 'shadow'
    if lever_enabled('disclosure_memo', uid):
        return 'serve'
    return None


@contextmanager
def shadow_comparison():
    try:
        yield
    except Exception as exc:
        # Even failures in optional telemetry must leave the live decision intact.
        with suppress(Exception):
            OUTCOMES.labels('cuts', 'error').inc()
            SHADOW.labels('cuts', 'unavailable').inc()
            _error(exc)


def _error(exc):
    disclosure_redis.backoff(exc)
    record_fallback(
        component='conversation_disclosure',
        from_mode='disclosure_memo',
        to_mode='firestore',
        reason='unavailable',
        outcome='degraded',
    )


def _encode(data):
    return json.dumps(data, separators=(',', ':'), allow_nan=False).encode()


def _signature(secret, key, data):
    purpose = hmac.digest(secret, b'omi:disclosure-memo:v1', 'sha256')
    return hmac.digest(purpose, _encode([key, data]), 'sha256').hex()


def micros(value):
    return (value - _EPOCH) // timedelta(microseconds=1)


def _valid(payload):
    if not isinstance(payload, dict) or payload.keys() - {'cuts_clean', 'cut_windows', 'markers_clean'}:
        return False
    if 'markers_clean' in payload and type(payload['markers_clean']) is not bool:
        return False
    windows = payload.get('cut_windows')
    return (
        type(payload.get('cuts_clean')) is bool
        and isinstance(windows, list)
        and len(windows) <= 64
        and payload['cuts_clean'] == (not windows)
        and all(isinstance(w, list) and len(w) == 2 and all(type(v) is int for v in w) and w[0] < w[1] for w in windows)
    )


def _fresh(observed):
    return type(observed) in (int, float) and 0 <= time.time() - observed < TTL - CLOCK_MARGIN


def disjoint(windows, cuts):
    try:
        targets = [(micros(a), micros(b)) for a, b in windows()]
        # Touching boundaries go live as well.
        return bool(targets) and all(a < b and (b < start or a > end) for a, b in targets for start, end in cuts)
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return False


@dataclass(repr=False)
class Lookup:
    shadow: bool
    key: str = ''
    secret: bytes = b''
    certificate: tuple = ()
    observed: float = 0
    payload: dict | None = None
    outcome: str = 'ineligible'

    def candidate(self, probe, windows=None):
        result = self.outcome
        if self.payload is not None:
            if self.payload.get(f'{probe}_clean') is True:
                result = 'hit_clean'
            elif probe == 'cuts' and windows is not None:
                clear = disjoint(windows, self.payload['cut_windows'])
                result = 'hit_disjoint' if clear else 'fallthrough_overlap'
        OUTCOMES.labels(probe, result).inc()
        return result

    def compare(self, probe, result, live):
        if not self.shadow:
            return
        if live is None or self.payload is None or f'{probe}_clean' not in self.payload:
            verdict = 'unavailable'
        elif result in ('hit_clean', 'hit_disjoint') and not live:
            verdict = 'mismatch_false_clean'
        elif result == 'fallthrough_overlap' and live:
            verdict = 'mismatch_other'
        elif result == 'miss' and self.payload[f'{probe}_clean'] != live:
            verdict = 'mismatch_other'
        else:
            verdict = 'match'
        SHADOW.labels(probe, verdict).inc()

    def add_markers(self, clean):
        if self.payload is not None:
            self.store(self.payload['cut_windows'], clean)

    def store(self, windows, markers_clean=None):
        if not _fenced() or not self.key or not _fresh(self.observed) or not disclosure_redis.available():
            return
        payload = {'cuts_clean': not windows, 'cut_windows': windows}
        if markers_clean is not None:
            payload['markers_clean'] = markers_clean
        if not _valid(payload):
            return
        try:
            data = [*self.certificate, self.observed, payload]
            raw = _encode([data, _signature(self.secret, self.key, data)])
            if len(raw) <= MAX_BYTES:
                disclosure_redis.client().set(self.key, raw, ex=TTL)
        except Exception as exc:
            OUTCOMES.labels('cuts', 'error').inc()
            _error(exc)


def lookup(uid, client, budget=None, *, shadow=False):
    lookup = Lookup(shadow)
    try:
        if not _fenced() or mode(uid) != ('shadow' if shadow else 'serve'):
            return lookup
        if budget is not None:
            if budget.truncated or not budget.remaining_documents or budget.remaining_seconds < 0.5:
                return lookup
            # Reserve a full two-second live probe plus token and Redis time on fallback.
            if not shadow and (
                budget.remaining_documents <= 4
                or budget.remaining_seconds < 2.6
                or (budget.available_scan_rows is not None and budget.available_scan_rows <= 4)
            ):
                return lookup
        secret = os.getenv('ENCRYPTION_SECRET', '').encode()
        if len(secret) < 32 or not disclosure_redis.available():
            return lookup
        client = client if client is not None else get_firestore_client()
        database = client._database_string
        owner = privacy_owner_key(uid)
        ref = client.collection(PRIVACY_COLLECTION).document(owner)
        if budget is not None and not shadow:
            budget.charge(1)
        # Never reuse a request or attempt snapshot, even for the same owner.
        snapshot = ref.get(timeout=0.25 if shadow else 0.5, retry=None)
        version = batch_privacy_attempt.token_version(snapshot)
        # A token-only authority starts at generation zero, as in privacy_negative_cache.
        generation = (snapshot.to_dict() or {}).get('generation', 0)
        if version is None or type(generation) is not int or generation < 0:
            return lookup
        key = disclosure_redis.key(database, owner)
        # A write can land between the live probes and a shadow GET. Authenticate
        # shadow samples under a separate schema so they can never authorize a hit.
        certificate = ('shadow-v2' if shadow else 'serve-v2', version, generation)
        raw = disclosure_redis.client().get(key)
        lookup = Lookup(shadow, key, secret, certificate, time.time(), outcome='miss')
        if raw is not None:
            if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
                raise ValueError('oversized disclosure memo')
            data, signature = json.loads(raw)
            if not hmac.compare_digest(signature, _signature(secret, key, data)):
                raise ValueError('invalid disclosure memo')
            schema, revision, stored_generation, observed, payload = data
            if (
                _encode((schema, revision, stored_generation)) == _encode(certificate)
                and _fresh(observed)
                and _valid(payload)
            ):
                lookup.payload = payload
                lookup.observed = observed
        return lookup
    except Exception as exc:
        _error(exc)
        return Lookup(shadow, outcome='error')
