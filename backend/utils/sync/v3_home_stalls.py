"""Distinct people with continuing pendant intake and a blocked V3 Home builder."""

import asyncio
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from prometheus_client import Gauge

from config.refactor_modes import default_on
from database import v3_home_stalls as store
from database._client import get_firestore_client
from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)
WINDOW = timedelta(hours=12)
INCIDENT = datetime(2026, 12, 25, 5, 46, tzinfo=timezone.utc)
REASONS = ('document_too_large', 'closure_budget', 'target_deleted', 'other')
STATES = ('held', 'new')
PEOPLE = Gauge('omi_v3_home_stalled_people', 'People by oldest pending epoch and builder cause', ['state', 'reason'])
OBSERVED = Gauge('omi_v3_home_stalls_observed_at_seconds', 'Last complete V3 Home census', ['scope'])


def cause(reason):
    if reason in ('v3_derived_budget', 'v3_source_closure_budget'):
        return 'closure_budget'
    return reason if reason in REASONS else 'other'


def candidates(builders):
    if len(builders) > store.MAX_BUILDERS:
        raise ValueError('builder cap')
    owners = {}
    for doc in builders:
        root, uid, collection, key = doc.reference.path.split('/')
        if (root, collection, key) != ('users', 'conversation_v3_leases', 'builder'):
            raise ValueError('unexpected lease')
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
    cards = store.recent_cards(client, uid, cutoff)
    for doc in cards:
        row = doc.to_dict()
        if not row.get('deleted') and not row.get('pre_pairing_quarantined') and row['status'] != 'failed':
            return None
    if len(cards) > store.MAX_CARDS:
        raise ValueError('card cap')
    return 'held' if since <= INCIDENT - WINDOW else 'new'


async def measure(*, firestore_client=None, now=None):
    if not await run_blocking(db_executor, default_on, 'V3_HOME_STALL_CENSUS_ENABLED'):
        return {}
    moment = now or datetime.now(timezone.utc)
    try:
        async with asyncio.timeout(90):
            client = firestore_client or await run_blocking(db_executor, get_firestore_client)
            owners = candidates(await run_blocking(db_executor, store.blocked_builders, client))
            gate = asyncio.Semaphore(4)

            async def one(uid, reason):
                async with gate:
                    return await run_blocking(db_executor, classify, client, uid, moment), reason

            results = await asyncio.gather(*(one(*item) for item in owners.items()), return_exceptions=True)
            if any(isinstance(result, BaseException) for result in results):
                raise ValueError('incomplete evidence')
            counts = Counter(results)
    except Exception:
        logger.warning('event=v3_home_stalls outcome=incomplete')
        return {}
    for state in STATES:
        for reason in REASONS:
            PEOPLE.labels(state, reason).set(counts[state, reason])
    OBSERVED.labels('all').set(moment.timestamp())
    return {state: sum(counts[state, reason] for reason in REASONS) for state in STATES}
