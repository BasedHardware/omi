"""One executor call per attempted recording. A cancelled tick can never start the next one."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

from google.api_core.exceptions import ServiceUnavailable

from config.conversations_v3 import controlled_recording_purge, released_audio_purge_paused
from database import (
    batch_go_privacy,
    go_conversation_purge as go,
    conversations_v3 as store,
    recording_purge_control as control,
)
from database.recording_purge_proof import Refused, precheck, require
from utils.conversations.v3 import metrics, purge_manifest
from utils.executors import db_executor, run_blocking, storage_executor
from utils.other import storage


def revision():
    if controlled_recording_purge() and released_audio_purge_paused():
        return os.getenv('K_REVISION', '')
    return ''


def prove_batch(client, row, cancelled):
    def prove(index):
        require(not cancelled.is_set() and control.now() < row['expires'])
        ref = control.receipt(client, row['slots'][index])
        data = control.read_entry(ref, None, row, index)
        entry = data['entry']
        require(data['state'] == 'approved' and data['epoch'] == row['epoch'])
        require(precheck(client, entry['uid'], entry['rid']) == entry['proof'])
        purge_manifest.check(client, entry)

    # Only the read-only preflight may overlap. Checkpoint a contiguous
    # prefix after all its owners pass, before spending any allowance.
    while row['proved'] < len(row['slots']):
        if monotonic() >= row.get('soft_deadline', float('inf')):
            return False
        end = min(row['proved'] + 4, len(row['slots']))
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(prove, range(row['proved'], end)))
        if not control.record_proof(client, row, revision(), end):
            return False
        row['proved'] = end
    return True


def execute(client, row, cancelled):
    epoch = row['epoch']
    try:
        if not prove_batch(client, row, cancelled):
            return False
        ref = control.receipt(client, row['slots'][row['cursor']])
        require(not cancelled.is_set())
        if monotonic() >= row.get('soft_deadline', float('inf')):
            return False
        reservation = control.reserve(client, row, ref, revision())
        if reservation is None:
            return False
        token, entry = reservation
        uid, rid = entry['uid'], entry['rid']
        with storage.audio_purge_gate(uid, controlled=True) as gate:

            def guard(tx):
                require(not cancelled.is_set())
                control.verify(client, tx, ref, token, revision(), gate, claimed=False)

            def fence():
                require(not cancelled.is_set())
                control.fence_object(client, token, revision(), epoch, ref.id)
                require(not cancelled.is_set())

            def record(batch, removed, size):
                control.acknowledge(client, batch, ref, removed, size)

            try:
                purge_manifest.check(client, entry)
            except ServiceUnavailable:
                # A confirmed read-only failure before close may spend a new attempt.
                control.finish(client, ref, token, revision(), gate, retry=True)
                return False
            closed = set()
            if go.workerd_url():
                from google.cloud import firestore

                firestore.transactional(guard)(client.transaction(read_only=True))
                if not batch_go_privacy.close_conversation(uid, rid):
                    control.finish(client, ref, token, revision(), gate, defer=True)
                    return False
                closed.add(rid)
                purge_manifest.check(client, entry)
            claim = store.claim_audio_purge(
                uid, rid, firestore_client=client, controlled=guard, go_closed=frozenset(closed)
            )
            require(claim and not (claim.blocked or claim.donor_ids or claim.go_source_ids) and claim.intakes == 'none')
            require(not cancelled.is_set())
            with ThreadPoolExecutor(max_workers=1) as pool:
                inventory = pool.submit(purge_manifest.check, client, entry)
                control.progress(client, ref, token, revision(), gate)
                inventory.result()
            purge_manifest.erase(client, entry, gate, fence, record)
            require(not cancelled.is_set())
            control.finish(client, ref, token, revision(), gate)
        return True
    except Exception as error:
        reason = 'mismatch' if isinstance(error, Refused) else 'unknown'
        control.stop(client, reason, expected=epoch, failure=reason)
        metrics.safe_metric(lambda: metrics.purge_status(control.state(client)))
        raise RuntimeError('controlled recording purge stopped') from None


async def sweep(client):
    if not controlled_recording_purge():
        return 0
    deadline = monotonic() + 35
    cancelled = Event()
    row = None
    try:
        while True:
            row = await run_blocking(db_executor, control.tick, client, revision())
            metrics.safe_metric(lambda: metrics.purge_status(row))
            if row['stopped'] or row['lease'] or not row['remaining']:
                return 0
            if monotonic() >= deadline:
                return 0
            if not await run_blocking(storage_executor, execute, client, dict(row, soft_deadline=deadline), cancelled):
                return 0
    except asyncio.CancelledError:
        cancelled.set()
        if row and not row['stopped']:
            await run_blocking(db_executor, control.stop, client, 'timeout', expected=row['epoch'], failure='unknown')
        raise
