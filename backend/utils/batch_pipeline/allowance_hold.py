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

from config.referral_campaign import GRANT_FIELD, campaign_enabled
from config.support_credit import FIELD as SUPPORT_CREDIT_FIELD, enabled as support_credit_enabled
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_allowance_hold import STATE, OWNERS, decrement, enabled, is_provider, restore_retry
from database.outbox_provider_stt import FirestoreProviderSttOutbox
from utils.batch_pipeline.scheduler import Scheduler
from utils.referral_campaign import effective_subscription_payload
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.firestore_read_origin import read_origin

CHECK_SECONDS = 300
CLAIM_SECONDS = 120
OWNER_BATCH_SIZE = 100
OWNER_CHECK_CONCURRENCY = 32


def generation(snapshot: dict, now: float) -> str:
    """Effective authority and its reset periods, never usage counters or content."""
    subscription = snapshot.get('subscription') or {}
    end = subscription.get('current_period_end')
    valid = isinstance(end, (int, float)) and end >= now
    clock = datetime.fromtimestamp(now, timezone.utc)
    promotions = campaign_enabled()
    grant = snapshot.get(GRANT_FIELD) if promotions else None
    # These are the grant fields admission composes. Keep its raw authority so
    # extensions are detected even while paid access masks a grant; the shared
    # effective projection also detects starts/ends and paid-coverage edges
    # without requiring a writer at the time boundary.
    grant_authority = (
        {field: grant.get(field) for field in ('campaign_id', 'status', 'starts_at', 'ends_at', 'paid_coverage')}
        if grant
        else None
    )
    effective = effective_subscription_payload(subscription, grant, now=clock)
    # The backfill day cap never parks batch units (it is enforced at sync upload),
    # so allowance holds reset with the month, as before the cap existed.
    reset_period = clock.strftime('%Y-%m')
    value = [subscription, valid, promotions, grant_authority, effective, reset_period]
    # A support grant or revoke changes the generation, so held work is
    # re-offered to admission at the owner's next check, not the next month.
    # Like promotions, the kill switch gates it: re-enabling re-offers once.
    # Appended only when present, so an owner with no credit keeps the exact
    # generation it had before the credit existed (no deploy-time re-offer wave).
    support_credit = (snapshot.get(SUPPORT_CREDIT_FIELD) or None) if support_credit_enabled() else None
    if support_credit is not None:
        value.append(support_credit)
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


class AllowanceHolds:
    def __init__(self, store, entitlement, *, provider_wake=None):
        self.store = store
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
                current, allowed = self.entitlement(owner['owner_id'], now, owner.get('generation'))

                def acknowledge(tx):
                    row = tx.get(OWNERS, key)
                    if row.get('token') != token:
                        return None
                    changed = current != row.get('generation')
                    row.update(
                        generation=current,
                        draining=changed and allowed,
                        after=None,
                        cutoff=now,
                        release_revision=row['revision'],
                    )
                    tx.put(OWNERS, key, row)
                    return row

                owner = self.store.run(acknowledge)
                if owner is None:
                    return 0
            segments = self.store.allowance_page(key, owner.get('after'), page_size) if owner.get('draining') else []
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
                    released += changed

            def finish(tx):
                row = tx.get(OWNERS, key)
                if row.get('token') != token:
                    return
                if not row.get('held_count'):
                    row['active'] = False
                more = row['active'] and len(segments) == page_size
                row.update(
                    after=after, draining=more, token='', lease_until=0.0, check_at=now if more else now + CHECK_SECONDS
                )
                tx.put(OWNERS, key, row)

            self.store.run(finish)
            return released
        except Exception:
            # Durable claim expires; no generation is fabricated on read failure.
            raise


def entitlement(uid: str, now: float, previous: str | None) -> tuple[str, bool]:
    # Serving imports this controller before any owner needs entitlement IO.
    # Keep the billing/provider dependency graph at its admission boundary.
    from utils.stt_cap_dispatch import funded_allowance
    from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS

    snapshot = (
        get_data_plane_firestore_client()
        .collection('users')
        .document(uid)
        .get(field_paths=['subscription', GRANT_FIELD, SUPPORT_CREDIT_FIELD])
    )
    if not snapshot.exists:
        raise RuntimeError('allowance owner unavailable')
    data = snapshot.to_dict()
    current = generation(data, now)
    if current == previous:
        return current, False
    allowance = funded_allowance(uid, lane='batch', support_credit=data.get(SUPPORT_CREDIT_FIELD))
    if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
        raise RuntimeError('allowance unavailable')
    return current, allowance.managed
