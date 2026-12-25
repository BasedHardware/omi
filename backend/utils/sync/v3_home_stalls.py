"""Distinct people with continuing pendant intake and a blocked V3 Home builder."""

import asyncio
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import median
from time import time

from prometheus_client import Gauge

from config.conversations_v3 import size_quarantine_filters
from config.refactor_modes import default_on
from database import v3_home_stalls as store
from database._client import get_firestore_client
from utils.conversations.fragment_visibility import is_completed_rule_discard
from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)
WINDOW = timedelta(hours=12)
INCIDENT = datetime(2026, 12, 25, 5, 46, tzinfo=timezone.utc)
REASONS = ('document_too_large', 'closure_budget', 'target_deleted', 'other')
STATES = ('held', 'new')
PEOPLE = Gauge('omi_v3_home_stalled_people', 'People by oldest pending epoch and builder cause', ['state', 'reason'])
OBSERVED = Gauge('omi_v3_home_stalls_observed_at_seconds', 'Last complete V3 Home census', ['scope'])
MOVING = Gauge('omi_v3_home_set_aside_people', 'People receiving cards with recordings set aside', ['scope'])
RECORDINGS = Gauge('omi_v3_home_set_aside_recordings', 'Still pending recordings for those people', ['scope'])
AGE = Gauge('omi_v3_home_set_aside_median_age_seconds', 'Median pending age of those recordings', ['scope'])


def cause(reason):
    if reason == 'full_locked_held':
        return 'document_too_large'
    if reason in ('v3_derived_budget', 'v3_source_closure_budget'):
        return 'closure_budget'
    return reason if reason in REASONS else 'other'


def owner(doc):
    root, uid, collection, key = doc.reference.path.split('/')
    if (root, collection, key) != ('users', 'conversation_v3_leases', 'builder'):
        raise ValueError('unexpected lease')
    return uid


def candidates(builders):
    if len(builders) > store.MAX_BUILDERS:
        raise ValueError('builder cap')
    owners = {}
    for doc in builders:
        uid = owner(doc)
        reason = doc.to_dict()['v3_blocked_reason']
        if not isinstance(reason, str) or not reason:
            raise ValueError('missing cause')
        # One current lease per owner. Break ties deterministically even on repeated evidence.
        owners[uid] = min(owners.get(uid, 'other'), cause(reason), key=REASONS.index)
    return owners


def classify(client, uid, now):
    cutoff = now - WINDOW
    oldest = store.pending_edge(client, uid, False)
    if not oldest:
        return None
    since = oldest[0].to_dict()['v3_pending_since']
    if since > oldest[0].read_time:
        raise ValueError('future pending clock')
    if since > cutoff:
        return None
    latest = store.pending_edge(client, uid, True)
    if not latest:
        raise ValueError('missing pending edge')
    # A previously stored recording can be marked pending again. Look past such
    # retries, but never infer inactivity from a truncated run of them.
    for doc in latest:
        stamp = doc.to_dict()['v3_pending_since']
        if not since <= stamp <= doc.read_time or doc.create_time > doc.read_time:
            raise ValueError('inconsistent pending clocks')
        if stamp <= cutoff:
            return None
        if doc.create_time > cutoff:
            break
    else:
        if len(latest) > store.MAX_ARRIVALS:
            raise ValueError('arrival cap')
        return None
    return 'held' if since <= INCIDENT - WINDOW else 'new'


def home_moves(client, uid, cutoff):
    cards = store.recent_cards(client, uid, cutoff)
    for doc in cards:
        row = doc.to_dict()
        if row.get('deleted') or row.get('pre_pairing_quarantined') or row['status'] == 'failed':
            continue
        if not is_completed_rule_discard(row):
            return True
    if len(cards) > store.MAX_CARDS:
        raise ValueError('card cap')
    return False


def active_holds(client, now):
    if not size_quarantine_filters():
        return {}
    builders = store.set_aside_builders(client)
    if len(builders) > store.MAX_SET_ASIDE_BUILDERS:
        raise ValueError('set-aside builder cap')
    if not builders:
        return {}
    # Use the builder's actual expiry, pull-back and head-switch semantics.
    from database.conversations_v3 import SIZE_QUARANTINE_MAX, _held_ids

    holds = {}
    for doc in builders:
        row = doc.to_dict()
        ids = row['v3_size_quarantine']
        stamps = row['v3_size_quarantine_at']
        if len(ids) > SIZE_QUARANTINE_MAX or any(not isinstance(stamps.get(rid), datetime) for rid in ids):
            raise ValueError('invalid holds')
        for rid in _held_ids(row, now):
            if not rid or '/' in rid or stamps[rid] > doc.read_time:
                raise ValueError('invalid hold')
            holds.setdefault(owner(doc), {})[rid] = stamps[rid]
    if sum(map(len, holds.values())) > store.MAX_SET_ASIDE_RECORDINGS:
        raise ValueError('recording cap')
    return holds


def pending_ages(client, uid, holds, now):
    docs = store.held_recordings(client, uid, holds)
    if {doc.id for doc in docs} != holds.keys() or len(docs) != len(holds):
        raise ValueError('incomplete recording read')
    ages = []
    for doc in docs:
        row = doc.to_dict() if doc.exists else {}
        if row.get('v3_pending') is not True or row['source'] != 'omi' or row['recording'] is not True:
            continue
        since = row['v3_pending_since']
        if since > doc.read_time:
            raise ValueError('future pending clock')
        if since <= holds[doc.id]:  # A newer obligation cannot inherit an old hold.
            ages.append((now - since).total_seconds())
    return ages


def account(client, uid, reason, holds, now):
    state = classify(client, uid, now) if reason else None
    if (state or holds) and home_moves(client, uid, now - WINDOW):
        return None, pending_ages(client, uid, holds, now) if holds else []
    return (state, reason) if state else None, []


async def measure(*, firestore_client=None, now=None):
    if not await run_blocking(db_executor, default_on, 'V3_HOME_STALL_CENSUS_ENABLED'):
        return {}
    moment = now or datetime.now(timezone.utc)
    try:
        async with asyncio.timeout(90):
            client = firestore_client or await run_blocking(db_executor, get_firestore_client)
            owners = candidates(await run_blocking(db_executor, store.blocked_builders, client))
            holds = await run_blocking(db_executor, active_holds, client, moment)
            gate = asyncio.Semaphore(4)

            async def one(uid):
                async with gate:
                    return await run_blocking(
                        db_executor, account, client, uid, owners.get(uid), holds.get(uid), moment
                    )

            results = await asyncio.gather(*(one(uid) for uid in owners.keys() | holds.keys()), return_exceptions=True)
            if any(isinstance(result, BaseException) for result in results):
                raise ValueError('incomplete evidence')
            counts = Counter(bucket for bucket, _ in results if bucket)
            moving = [ages for _, ages in results if ages]
            ages = [age for group in moving for age in group]
    except Exception:
        logger.warning('event=v3_home_stalls outcome=incomplete')
        return {}
    for state in STATES:
        for reason in REASONS:
            PEOPLE.labels(state, reason).set(counts[state, reason])
    MOVING.labels('all').set(len(moving))
    RECORDINGS.labels('all').set(len(ages))
    AGE.labels('all').set(median(ages) if ages else 0)
    # A scrape during the reads still contains the previous pass. Publish the
    # completion clock last, keeping moment solely for classification and ages.
    OBSERVED.labels('all').set(time())
    return {state: sum(counts[state, reason] for reason in REASONS) for state in STATES}
