"""Allowance parking, independent of compute retries and ordered-result discovery.

The owner cursor is a discovery hint, never permission to spend. Every released
unit still goes through the worker's normal, current admission decision.
"""

from datetime import datetime, timezone
from concurrent.futures import as_completed
import contextvars
import hashlib
import json
import logging
import uuid

from prometheus_client import Counter

from config import batch_idle_backlog
from config.support_credit import FIELD as SUPPORT_CREDIT_FIELD, enabled as support_credit_enabled
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_allowance_hold import STATE, OWNERS, decrement, enabled, is_provider, restore_retry
from database.outbox_provider_stt import FirestoreProviderSttOutbox
from config.policy.kill_switches import kill_switch
from utils.observability.queue_flow import record_queue_rows
from utils.batch_pipeline.scheduler import Scheduler
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.firestore_read_origin import read_origin

CHECK_SECONDS = 300
CLAIM_SECONDS = 120
OWNER_BATCH_SIZE = 100
OWNER_CHECK_CONCURRENCY = 32
# Stored generations this many UTC months back can still be recognised as a
# pure rollover when the owner row predates the stored authority.
ROLLOVER_LOOKBACK_MONTHS = 3
FREE_PLANS = ('basic', 'free')

# Readback for the 2027-01-01 rollover (SCA-6157): one increment per owner
# check that observed a changed generation, labelled by the policy decision.
GENERATION_CHANGES = Counter(
    'omi_batch_allowance_generation_changes_total',
    'Allowance owner generation changes, by release decision',
    ['outcome'],
)


def _authority_inputs(snapshot: dict, now: float) -> tuple[list, object]:
    """Effective authority (never usage counters or content) and the optional support credit."""
    subscription = snapshot.get('subscription') or {}
    end = subscription.get('current_period_end')
    valid = isinstance(end, (int, float)) and end >= now
    # A support grant or revoke changes the generation, so held work is
    # re-offered to admission at the owner's next check, not the next month.
    # The kill switch gates it: re-enabling re-offers once.
    # Appended only when present, so an owner with no credit keeps the exact
    # generation it had before the credit existed (no deploy-time re-offer wave).
    support_credit = (snapshot.get(SUPPORT_CREDIT_FIELD) or None) if support_credit_enabled() else None
    # The `False, None, subscription` slots are the retired referral campaign's
    # disabled shape (promotions off, no grant, effective plan == stored plan).
    # They stay so every stored generation and authority hash is unchanged.
    return [subscription, valid, False, None, dict(subscription)], support_credit


def _digest(value: list) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _generation_for(value: list, support_credit, month: str) -> str:
    # The backfill day cap never parks batch units (it is enforced at sync upload),
    # so allowance holds reset with the month, as before the cap existed.
    value = [*value, month]
    if support_credit is not None:
        value.append(support_credit)
    return _digest(value)


def _prior_months(now: float, count: int) -> list[str]:
    clock = datetime.fromtimestamp(now, timezone.utc)
    year, month = clock.year, clock.month
    labels = []
    for _ in range(count):
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        labels.append(f'{year:04d}-{month:02d}')
    return labels


def generation(snapshot: dict, now: float) -> str:
    """Effective authority and its reset periods, never usage counters or content."""
    value, support_credit = _authority_inputs(snapshot, now)
    return _generation_for(value, support_credit, datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m'))


def prior_generations(snapshot: dict, now: float) -> frozenset[str]:
    """The generations today's authority produced in the previous few UTC months.

    A stored generation in this set differs from the current one only by its
    month, which identifies a rollover for an owner row written before the
    controller stored ``authority`` (SCA-6157).
    """
    value, support_credit = _authority_inputs(snapshot, now)
    return frozenset(
        _generation_for(value, support_credit, month) for month in _prior_months(now, ROLLOVER_LOOKBACK_MONTHS)
    )


def plain_free(snapshot: dict) -> bool:
    """Stored plan is free and no support credit is on record.

    For such an owner a changed generation can only fund the monthly free
    allowance, which David's 2026-12-01 policy does not spend on held audio,
    so no legitimate paid or credit release is withheld by holding it.
    Any credit field, even an expired or disabled one, is not plain.
    """
    if snapshot.get(SUPPORT_CREDIT_FIELD):
        return False
    return (snapshot.get('subscription') or {}).get('plan', 'basic') in FREE_PLANS


def authority(snapshot: dict, now: float) -> str:
    """The generation's inputs except the usage month (SCA-6157).

    Equal authority across a changed generation means only the month rolled
    over. The generation hash itself is unchanged, so deploying this cannot
    cause a re-offer wave.
    """
    value, support_credit = _authority_inputs(snapshot, now)
    if support_credit is not None:
        value.append(support_credit)
    return _digest(value)


def rollover_hold_enabled() -> bool:
    """On unless off: a usage-month rollover alone does not release held audio.

    David, 2026-12-01: over-allowance audio stays parked until the owner
    chooses to process it. Plan, grant and support-credit changes still
    release. ``off`` restores the monthly re-offer.
    """
    return kill_switch('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', log=False)


class Entitlement(tuple):
    """``(generation, allowed)`` that also carries the period-free ``authority``.

    A plain 2-tuple from an injected resolver still works; it has no authority,
    so the controller cannot tell a rollover apart and keeps releasing.
    ``prior`` holds the generations the same authority produced in earlier
    months, and ``free`` whether the owner is plain free (``plain_free``), for
    owner rows that have no stored authority.
    """

    authority: str | None
    prior: frozenset
    free: bool

    def __new__(
        cls,
        current: str,
        allowed: bool,
        authority_value: str | None = None,
        prior: frozenset = frozenset(),
        free: bool = False,
    ):
        made = super().__new__(cls, (current, allowed))
        made.authority = authority_value
        made.prior = prior
        made.free = free
        return made


def _classify(row: dict, current: str, period_free: str | None, prior: frozenset, free: bool) -> str | None:
    """Why the acknowledged generation changed, or None when it did not.

    ``rollover``: only the usage month changed. A row that predates the stored
    authority and matches no recent month is ambiguous: ``legacy_free`` when
    the owner is plain free (held like a rollover, since only the free monthly
    allowance could fund it), otherwise ``legacy_unmatched`` (legacy release,
    so paid, grant and credit changes are never withheld).
    """
    previous = row.get('generation')
    if previous == current:
        return None
    if previous is None:
        return 'first_check'
    if period_free is None:
        return 'unknown'  # Injected resolver without authority: legacy release.
    stored = row.get('authority')
    if stored is not None:
        return 'rollover' if stored == period_free else 'authority_changed'
    # Acknowledged before the authority was stored: the old generation is
    # today's authority at an earlier month exactly when nothing else changed.
    if previous in prior:
        return 'rollover'
    return 'legacy_free' if free else 'legacy_unmatched'


class AllowanceHolds:
    def __init__(self, store, entitlement, *, idle_until=0.0, grace=None, provider_wake=None):
        self.idle_until = idle_until
        self.store = store
        # Optional ``grace(owner_row, now)``: may write the owner's one automatic
        # grace credit before the entitlement read below sees it. Never raises.
        self.grace = grace
        # Returns (generation, eligible). Resolver failures raise, leaving the
        # generation unacknowledged, so a transport fault cannot strand a month.
        self.entitlement = entitlement
        self.provider_wake = provider_wake or FirestoreProviderSttOutbox().wake

    @read_origin('job:batch_allowance_hold:tick')
    def tick(self, now: float, *, owners: int = OWNER_BATCH_SIZE, page_size: int = 100) -> int:
        page_size = max(1, min(page_size, 100))
        if not enabled():
            released = 0
            for segment in self.store.allowance_page(None, None, page_size):

                def rollback(tx):
                    job = tx.get('jobs', segment)
                    if job.get('state') != STATE:
                        return None
                    key = job['owner_key']
                    owner = tx.get(OWNERS, key)
                    wake = self._release(tx, job, now, rollback=True)
                    if owner:
                        decrement(owner)
                        tx.put(OWNERS, key, owner)
                    return (wake,)

                try:
                    outcome = self.store.run(rollback)
                    if outcome is not None:
                        released += 1
                        self._wake(segment, outcome[0])
                except BatchPrivacyBlocked:
                    self.store.quarantine_fenced(segment, now)
            return released
        released = 0
        keys = self.store.allowance_owners(now, owners)
        if keys:
            # The maintenance caller runs on sync_executor. Fan out only the
            # customer reads and per-owner transactions to the shared DB pool,
            # with a small fixed window so the controller cannot flood it.
            from utils.executors import db_executor

            for start in range(0, len(keys), OWNER_CHECK_CONCURRENCY):
                futures = []
                for key in keys[start : start + OWNER_CHECK_CONCURRENCY]:
                    context = contextvars.copy_context()
                    futures.append(db_executor.submit(context.run, self._owner, key, now, page_size))
                for future in as_completed(futures):
                    try:
                        released += future.result()
                    except Exception as error:
                        logging.getLogger(__name__).warning(
                            'event=batch_allowance_hold outcome=retry exception_type=%s', type(error).__name__
                        )
        return released

    @staticmethod
    def _release(tx, job: dict, now: float, *, rollback: bool = False) -> str | None:
        if is_provider(job):
            restore_retry(job, now)
            job.update(
                state='provider_pending',
                compute_decision={'outcome': 'unattempted'},
                provider_allowance_released_at=now,
            )
            tx.put('jobs', job['segment_id'], job)
            return FirestoreProviderSttOutbox.reopen_in_transaction(tx, job, now)
        if rollback:
            restore_retry(job, now)
            tx.put('jobs', job['segment_id'], job)
        else:
            Scheduler.release_allowance_in_transaction(tx, job, now)
        return None

    def _wake(self, segment: str, token: str | None) -> None:
        if token is None:
            return
        try:
            self.provider_wake(segment, token)
        except Exception as error:
            # The committed outbox can be re-woken by the provider outbox sweep.
            logging.getLogger(__name__).warning(
                'event=batch_provider_stt action=allowance_release_wake outcome=failed exception_type=%s',
                type(error).__name__,
            )

    def _owner(self, key: str, now: float, page_size: int) -> int:
        token = uuid.uuid4().hex

        def claim(tx):
            row = tx.get(OWNERS, key)
            if not row.get('active') or row.get('check_at', 0) > now or row.get('lease_until', 0) > now:
                return None
            row.update(token=token, lease_until=now + CLAIM_SECONDS, check_at=now + CLAIM_SECONDS)
            tx.put(OWNERS, key, row)
            return row

        owner = self.store.run(claim)
        if owner is None:
            return 0
        try:
            # While draining an acknowledged generation, no repeated funded
            # allowance RPC per page. Dispatch still reauthorizes every unit.
            if not owner.get('draining'):
                if self.grace is not None:
                    self.grace(owner, now)
                result = self.entitlement(owner['owner_id'], now, owner.get('generation'))
                current, allowed = result
                period_free = getattr(result, 'authority', None)
                prior = getattr(result, 'prior', frozenset())
                free = getattr(result, 'free', False)
                decisions: list[tuple[str | None, bool]] = []

                def acknowledge(tx):
                    decisions.clear()
                    row = tx.get(OWNERS, key)
                    if row.get('token') != token:
                        return None
                    changed = current != row.get('generation')
                    # Same authority, different generation: only the usage month
                    # rolled over. Acknowledge it without re-offering held audio.
                    kind = _classify(row, current, period_free, prior, free)
                    hold = kind in ('rollover', 'legacy_free') and rollover_hold_enabled()
                    if changed:
                        decisions.append((kind, hold))
                    row.update(
                        generation=current,
                        draining=changed and allowed and not hold,
                        after=None,
                        cutoff=now,
                        release_revision=row['revision'],
                    )
                    if period_free is not None:
                        row['authority'] = period_free
                    tx.put(OWNERS, key, row)
                    return row

                owner = self.store.run(acknowledge)
                if owner is None:
                    return 0
                if decisions:
                    # Transactions may retry; decisions holds only the committed attempt.
                    kind, hold = decisions[-1]
                    if kind == 'rollover':
                        GENERATION_CHANGES.labels(outcome='rollover_held' if hold else 'rollover_reoffered').inc()
                    elif kind == 'first_check':
                        GENERATION_CHANGES.labels(outcome='first_check').inc()
                    elif kind == 'authority_changed':
                        GENERATION_CHANGES.labels(outcome='authority_changed').inc()
                    elif kind == 'legacy_free' and hold:
                        GENERATION_CHANGES.labels(outcome='legacy_free_held').inc()
                    elif kind in ('legacy_free', 'legacy_unmatched'):
                        GENERATION_CHANGES.labels(outcome='legacy_generation_unmatched').inc()
                    else:
                        GENERATION_CHANGES.labels(outcome='unknown').inc()
            idle = not owner.get('draining') and now < self.idle_until and batch_idle_backlog.enabled()
            if idle:
                page_size = min(page_size, batch_idle_backlog.RELEASE_PAGE)
                segments = self.store.allowance_page(
                    key, owner.get('idle_after'), page_size, before=batch_idle_backlog.capture_cutoff(now)
                )
            else:
                segments = (
                    self.store.allowance_page(key, owner.get('after'), page_size) if owner.get('draining') else []
                )
            released, after = 0, owner.get('after')
            for segment in segments:

                def release(tx):
                    row = tx.get(OWNERS, key)
                    job = tx.get('jobs', segment)
                    if row.get('token') != token or row.get('lease_until', 0) <= now:
                        return None
                    if job.get('state') != STATE or job.get('owner_key') != key:
                        return None
                    cursor = [job['capture_at'], job['segment_id']]
                    if idle:
                        if not batch_idle_backlog.enabled():
                            return cursor, False, None
                        if (job.get('idle_backlog') or {}).get('releases', 0) >= 3:
                            return cursor, None, None
                        return cursor, Scheduler.release_backlog_in_transaction(tx, job, now), None
                    # A new refusal in this generation must not be reoffered
                    # indefinitely while a large owner's earlier page drains.
                    if job['allowance_held_at'] > owner['cutoff']:
                        return cursor, False, None
                    wake = self._release(tx, job, now)
                    row['held_count'] = max(0, row.get('held_count', 0) - 1)
                    tx.put(OWNERS, key, row)
                    return cursor, True, wake

                try:
                    outcome = self.store.run(release)
                except BatchPrivacyBlocked:
                    self.store.quarantine_fenced(segment, now)
                    outcome = None
                if outcome:
                    after, changed, wake = outcome
                    self._wake(segment, wake)
                    if not changed:
                        record_queue_rows('batch_allowance', 'noop')
                    if changed is None:
                        from utils.batch_pipeline.idle_promote import CHURN

                        CHURN.inc()
                    else:
                        released += changed

            def finish(tx):
                row = tx.get(OWNERS, key)
                if row.get('token') != token:
                    return
                if not row.get('held_count'):
                    row['active'] = False
                more = row['active'] and len(segments) == page_size
                row.update(
                    after=None if idle else after,
                    idle_after=after if idle and more else None,
                    draining=more and not idle,
                    token='',
                    lease_until=0.0,
                    check_at=now if more else now + CHECK_SECONDS,
                )
                tx.put(OWNERS, key, row)

            self.store.run(finish)
            return released
        except Exception:
            # Durable claim expires; no generation is fabricated on read failure.
            raise


def entitlement(uid: str, now: float, previous: str | None) -> Entitlement:
    # Serving imports this controller before any owner needs entitlement IO.
    # Keep the billing/provider dependency graph at its admission boundary.
    from utils.stt_cap_dispatch import funded_allowance
    from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS

    snapshot = (
        get_data_plane_firestore_client()
        .collection('users')
        .document(uid)
        .get(field_paths=['subscription', SUPPORT_CREDIT_FIELD])
    )
    if not snapshot.exists:
        raise RuntimeError('allowance owner unavailable')
    data = snapshot.to_dict()
    current = generation(data, now)
    period_free = authority(data, now)
    if current == previous:
        return Entitlement(current, False, period_free)
    prior = prior_generations(data, now)
    free = plain_free(data)
    allowance = funded_allowance(uid, lane='batch', support_credit=data.get(SUPPORT_CREDIT_FIELD))
    if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
        raise RuntimeError('allowance unavailable')
    return Entitlement(current, allowance.managed, period_free, prior, free)
