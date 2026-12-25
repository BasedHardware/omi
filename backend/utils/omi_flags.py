"""In-process evaluation of Omi-owned feature flags (the PostHog flag replacement).

Every process holds one snapshot of ``database.omi_flags`` and re-checks its
version at most every ``REDIS_CHECK_SECONDS`` (Redis fast path) and
``STORE_POLL_SECONDS`` (Firestore ``meta`` doc, always, so a writer without Redis
access still propagates). A failed refresh keeps the last good snapshot.

A key absent from the store is ``None`` to callers: they keep their previous
source (PostHog) or the registry fail value. That makes migration per flag:
writing a rule moves that key, deleting it moves it back.

Rollout bucketing is PostHog's (``sha1("{key}.{uid}")`` over 15 hex digits), so a
flag imported at the same percentage keeps the same users.
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import dataclass, field, replace
from threading import Lock
from typing import Any, Mapping

from config.flag_evaluations import record as record_evaluation
from config.reliability_experiments import RECEIPT_LONG_POLL_FLAG_KEY
from database import omi_flags as store
from database.omi_flags import FLAG_PLATFORMS, InvalidFlagPlatformsError, parse_platforms
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

REDIS_CHECK_SECONDS = 15.0
STORE_POLL_SECONDS = 60.0
_LONG_SCALE = float(0xFFFFFFFFFFFFFFF)
CLIENT_SURFACES = ('macos', 'mobile', 'web-app', 'windows')
MOBILE_BATCH_UPLOAD_HOLD = 'mobile-batch-upload-hold'
# Only a wire alias for released phones, never an independently selectable experiment.
LEGACY_RECEIPT_FINISHED_NOTE_FLAG_KEY = 'receipt_finished_note'

# The mobile switches Omi flips when a feature must stop: every `ops_kill` row with role `kill` in
# config/feature-flags.yaml. A phone with analytics off reads only these, without an account.
MOBILE_EMERGENCY_SWITCHES = frozenset(
    {
        'listen_foreground_legacy',
        'mobile-battery-display-guard-off',
        'mobile-cv1-wal-repair-off',
        'mobile-free-tier-on-device-stt-disabled',
        'mobile-held-replay-backoff-disabled',
        'mobile-legacy-pause-ring-drop-off',
        'mobile-local-preview-disabled',
        'mobile-on-device-queue-isolation-disabled',
        'mobile-on-device-runner-disabled',
        'mobile-parked-recording-recheck-off',
        'mobile-phone-first-disabled',
        'mobile-phone-mic-disabled',
        'mobile-ring-legacy-backoff-off',
        'mobile-ring-legacy-dedup-off',
        'mobile-ring-legacy-resync-off',
        'mobile-ring-legacy-windows-off',
        'mobile-ring-raw-record-off',
        'mobile-speaker-whole-voice-default-off',
        'mobile-speech-analyzer-disabled',
        'mobile-wal-delta-index-off',
        'mobile-wal-source-positions-off',
        'mobile-wal-temporary-503-retry-off',
        'pendant_stop_question_off',
        'task_presence_identity_key',
        'wal_sqlite_store_off',
        'wal_worker_mutations_off',
    }
)


@dataclass(frozen=True)
class FlagRule:
    key: str
    active: bool = False
    rollout_percentage: float = 0.0
    variant: str | None = None
    payload: str | None = None
    allow_uids: frozenset[str] = frozenset()
    deny_uids: frozenset[str] = frozenset()
    surfaces: tuple[str, ...] = ()
    platforms: tuple[str, ...] = ()

    @classmethod
    def from_doc(cls, key: str, doc: Mapping[str, Any]) -> 'FlagRule':
        platforms = parse_platforms(doc.get('platforms', ()))
        pct = float(doc.get('rollout_percentage') or 0)
        variant = doc.get('variant')
        payload = doc.get('payload')
        return cls(
            key=key,
            active=doc.get('active') is True,
            rollout_percentage=min(100.0, max(0.0, pct)),
            variant=variant if isinstance(variant, str) and variant else None,
            payload=payload if isinstance(payload, str) and payload else None,
            allow_uids=frozenset(str(u) for u in doc.get('allow_uids') or ()),
            deny_uids=frozenset(str(u) for u in doc.get('deny_uids') or ()),
            surfaces=tuple(str(s) for s in doc.get('surfaces') or ()),
            platforms=platforms,
        )


@dataclass(frozen=True)
class Resolved:
    enabled: bool
    variant: str | None = None
    payload: str | None = None


@dataclass(frozen=True)
class Snapshot:
    version: int | None = None
    rules: Mapping[str, FlagRule] = field(default_factory=dict)

    @property
    def loaded(self) -> bool:
        return self.version is not None


EMPTY = Snapshot()


def rollout_hash(key: str, uid: str) -> float:
    # Bucketing, not security: must match PostHog's SHA-1 bit for bit so imported cohorts do not move.
    digest = hashlib.sha1(f'{key}.{uid}'.encode('utf-8'), usedforsecurity=False).hexdigest()[:15]
    return int(digest, 16) / _LONG_SCALE


def evaluate(rule: FlagRule, uid: str, platform: str | None = None) -> Resolved:
    resolved = _evaluate(rule, uid, platform)
    record_evaluation(rule.key, resolved.enabled)
    return resolved


def _evaluate(rule: FlagRule, uid: str, platform: str | None) -> Resolved:
    if rule.platforms and platform not in rule.platforms:
        return Resolved(False)
    if not rule.active or uid in rule.deny_uids:
        return Resolved(False)
    if uid not in rule.allow_uids:
        if rule.rollout_percentage <= 0:
            return Resolved(False)
        if rule.rollout_percentage < 100 and rollout_hash(rule.key, uid) >= rule.rollout_percentage / 100:
            return Resolved(False)
    return Resolved(True, rule.variant, rule.payload)


def admits_everyone(rule: FlagRule) -> bool:
    """True when ``evaluate`` answers enabled for every uid on the server: active, at 100 %, nobody
    denied and no platform limit (a server read carries no platform)."""
    return rule.active and rule.rollout_percentage >= 100 and not rule.deny_uids and not rule.platforms


class _SnapshotCache:
    def __init__(self) -> None:
        self._lock = Lock()
        self._snapshot = EMPTY
        self._redis_checked_at = float('-inf')
        self._store_checked_at = float('-inf')
        self._refreshed_ok_at = float('-inf')

    def reset(self) -> None:
        with self._lock:
            self._snapshot = EMPTY
            self._redis_checked_at = self._store_checked_at = self._refreshed_ok_at = float('-inf')

    def age_seconds(self) -> float:
        return time.monotonic() - self._refreshed_ok_at

    def get(self) -> Snapshot:
        now = time.monotonic()
        if now - self._redis_checked_at < REDIS_CHECK_SECONDS and now - self._store_checked_at < STORE_POLL_SECONDS:
            return self._snapshot
        # Once loaded, a refresh in another thread never blocks readers; they serve the current snapshot.
        if not self._lock.acquire(blocking=not self._snapshot.loaded):
            return self._snapshot
        try:
            self._refresh(now)
            return self._snapshot
        finally:
            self._lock.release()

    def _refresh(self, now: float) -> None:
        if store.store_target() is None:
            self._snapshot = EMPTY
            self._redis_checked_at = self._store_checked_at = now
            return
        current = self._snapshot.version
        remote: int | None = None
        if now - self._redis_checked_at >= REDIS_CHECK_SECONDS:
            self._redis_checked_at = now
            remote = store.read_redis_version()
        try:
            # Inside the try: client construction (ADC, database id) fails like a read and keeps the snapshot.
            client = store.flags_client()
            if now - self._store_checked_at >= STORE_POLL_SECONDS or (remote is not None and remote != current):
                self._store_checked_at = now
                version, docs = store.read_all(client) if current is None else (store.read_version(client), None)
                if docs is None and version != current:
                    version, docs = store.read_all(client)
                if docs is not None:
                    self._snapshot = Snapshot(version, {key: _rule_from_store(key, doc) for key, doc in docs.items()})
                self._refreshed_ok_at = now
        except Exception as exc:
            self._refreshed_ok_at = float('-inf')
            record_fallback(
                component='feature_flags',
                from_mode='store',
                to_mode='last_known_good' if self._snapshot.loaded else 'none',
                reason='other',
                outcome='degraded',
                log=logger,
                failure_subtype=type(exc).__name__[:64],
            )


def _rule_from_store(key: str, doc: Mapping[str, Any]) -> FlagRule:
    try:
        return FlagRule.from_doc(key, doc)
    except InvalidFlagPlatformsError:
        record_fallback(
            component='feature_flags',
            from_mode='store',
            to_mode='disabled',
            reason='other',
            outcome='degraded',
            log=logger,
            failure_subtype='invalid_rule_platforms',
        )
        return FlagRule.from_doc(key, {'surfaces': doc.get('surfaces')})


_cache = _SnapshotCache()


def snapshot() -> Snapshot:
    return _cache.get()


def snapshot_age_seconds() -> float:
    """Seconds since the flag store itself was last read; inf if never, or if the latest read failed. Redis
    only hints when to read, and can lag an "off". Other flags keep serving the last good snapshot; a policy
    that must not outlive an "off" checks this."""
    return _cache.age_seconds()


def resolve(key: str, uid: str) -> Resolved | None:
    """The flag for ``uid``, or None when the store is unconfigured, unreadable, or has no rule for ``key``."""
    if key == LEGACY_RECEIPT_FINISHED_NOTE_FLAG_KEY:
        key = RECEIPT_LONG_POLL_FLAG_KEY
    rule = snapshot().rules.get(key)
    return evaluate(rule, uid) if rule is not None else None


def admits_shared_capture_receipts(uid: str) -> bool:
    """The accounts the mobile rule enrolls: its allow list and its rollout percentage, the same answer
    ``GET /v1/flags`` gives the phone. The rule's platform limit is ignored here (a server read carries
    no platform): a phone the limit keeps out never negotiates receipts, so admitting its account is inert.
    """
    rule = snapshot().rules.get('shared_capture_receipts')
    return bool(rule and 'mobile' in rule.surfaces and evaluate(replace(rule, platforms=()), uid).enabled)


def admits_chunk_diagnostics(uid: str, platform: str) -> bool:
    """Use the server enrollment at write time, including platform limits and explicit exclusions."""
    rule = snapshot().rules.get('mobile-private-chunk-diagnostics')
    return bool(rule and 'mobile' in rule.surfaces and evaluate(rule, uid, platform).enabled)


SUPERWALL_PAYWALL_FLAG_KEY = 'superwall-paywalls'


def in_superwall_paywall_layer(uid: str) -> bool:
    """True when the Superwall paywalls rule enrolls ``uid``: its paywalls come from Superwall.

    The decline-moment paywall test refuses these accounts so nobody is in both. The rule's rollout
    percentage is the enrolled share of all accounts; its platform limit is ignored here on purpose
    (a server read carries no platform), so the answer never depends on which phone asked. No rule,
    an inactive rule or an unreadable store enrolls nobody.
    """
    rule = snapshot().rules.get(SUPERWALL_PAYWALL_FLAG_KEY)
    return bool(rule and evaluate(replace(rule, platforms=()), uid).enabled)


def shows_superwall_paywall(uid: str, platform: str | None) -> bool:
    """True when the Superwall paywall rule enrolls ``uid`` on the phone platform that asked.

    The reservation above ignores the rule's platform limit; this honours it, the way the phone's
    own flag read does. A request that names no phone platform (web, desktop, no header) is never
    enrolled, whatever the rule says. No rule, an inactive rule or an unreadable store enrolls nobody.
    """
    if platform not in FLAG_PLATFORMS:
        return False
    rule = snapshot().rules.get(SUPERWALL_PAYWALL_FLAG_KEY)
    return bool(rule and evaluate(rule, uid, platform).enabled)


def _build_number(value: str | None) -> int | None:
    if not value or not value.isascii() or not value.isdecimal():
        return None
    try:
        return int(value)
    except ValueError:
        # Python rejects excessively long decimal input.
        return None


def resolve_surface(
    uid: str, surface: str, platform: str | None = None, *, app_build: str | None = None
) -> tuple[int | None, dict[str, Resolved]]:
    snap = snapshot()
    resolved = {}
    for key, rule in sorted(snap.rules.items()):
        if surface not in rule.surfaces or key == LEGACY_RECEIPT_FINISHED_NOTE_FLAG_KEY:
            continue
        if key == MOBILE_BATCH_UPLOAD_HOLD and platform == 'ios':
            minimum = _build_number(os.getenv('MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD'))
            build = _build_number(app_build)
            if not minimum or build is None or build < minimum:
                resolved[key] = Resolved(False)
                continue
        resolved[key] = evaluate(rule, uid, platform)
    if surface == 'mobile' and RECEIPT_LONG_POLL_FLAG_KEY in resolved:
        # Released phones read both names from this snapshot, including at fractional rollouts.
        resolved[LEGACY_RECEIPT_FINISHED_NOTE_FLAG_KEY] = resolved[RECEIPT_LONG_POLL_FLAG_KEY]
    return snap.version, resolved


def emergency_switches(platform: str) -> tuple[int | None, dict[str, bool]]:
    """The mobile emergency switches whose answer is the same for every person on ``platform``.

    Names no one, so a rule for only some people (a percentage, an allow or a deny list) is left out.
    """
    snap = snapshot()
    answers = {}
    for key in sorted(MOBILE_EMERGENCY_SWITCHES):
        rule = snap.rules.get(key)
        if rule is None or 'mobile' not in rule.surfaces:
            continue
        if not rule.active or (rule.platforms and platform not in rule.platforms):
            answers[key] = False
        elif rule.rollout_percentage >= 100 and not rule.deny_uids:
            answers[key] = True
        elif rule.rollout_percentage <= 0 and not rule.allow_uids:
            answers[key] = False
    return snap.version, answers


def superwall_reserves(uid: str, platform: str | None) -> bool:
    """True when the Superwall paywalls rule takes ``uid`` on the phone that asked (``X-App-Platform``).

    A request that names its platform gets the rule's platform limit, so an iOS-only rule leaves an
    Android reader to the other paywall tests. A request with no platform falls back to the
    platform-blind reservation (``in_superwall_paywall_layer``), so nobody is in both experiments.
    """
    platform = platform.strip().lower() if isinstance(platform, str) and platform.strip() else None
    if platform is None:
        return in_superwall_paywall_layer(uid)
    rule = snapshot().rules.get(SUPERWALL_PAYWALL_FLAG_KEY)
    return bool(rule and evaluate(rule, uid, platform).enabled)
