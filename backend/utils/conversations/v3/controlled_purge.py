"""One executor call per attempted recording. A cancelled tick can never start the next one."""

import asyncio
import os
from threading import Event

from google.api_core.exceptions import ServiceUnavailable

from config.conversations_v3 import controlled_recording_purge, released_audio_purge_paused
from database import conversations_v3 as store, recording_purge_control as control
from database.recording_purge_proof import Refused, precheck, require
from utils.conversations.v3 import metrics, purge_manifest
from utils.executors import db_executor, run_blocking, storage_executor
from utils.other import storage


def revision():
    if controlled_recording_purge() and released_audio_purge_paused():
        return os.getenv('K_REVISION', '')
    return ''


def prove_batch(client, row, cancelled):
    for index, slot in enumerate(row['slots']):
        require(not cancelled.is_set() and control.now() < row['expires'])
        ref = control.receipt(client, slot)
        data = control.read_entry(ref, None, row, index)
        entry = data['entry']
        require(data['state'] == 'approved' and data['epoch'] == row['epoch'])
        require(precheck(client, entry['uid'], entry['rid']) == entry['proof'])
        purge_manifest.check(client, entry)


def execute(client, row, cancelled):
    epoch = row['epoch']
    try:
        if row['cursor'] == 0 and not row.get('checked'):
            prove_batch(client, row, cancelled)
        ref = control.receipt(client, row['slots'][row['cursor']])
        require(not cancelled.is_set())
        reservation = control.reserve(client, row, ref, revision())
        if reservation is None:
            return False
        token, entry = reservation
        uid, rid = entry['uid'], entry['rid']
        try:
            purge_manifest.check(client, entry)
        except ServiceUnavailable:
            # Only a positively read-only error can be retried without reconciliation.
            control.finish(client, ref, token, revision(), None, retry=True)
            return False
        with storage.audio_purge_gate(uid, controlled=True) as gate:

            def guard(tx):
                require(not cancelled.is_set())
                control.verify(client, tx, ref, token, revision(), gate, claimed=False)

            def fence(removed=None):
                require(not cancelled.is_set())
                control.progress(client, ref, token, revision(), gate, removed)

            purge_manifest.check(client, entry)
            # The transactional proof excludes Go even for an unbound root where
            # a worker is configured. No external close or unfenced jobs can run.
            claim = store.claim_audio_purge(uid, rid, firestore_client=client, controlled=guard)
            require(claim and not (claim.blocked or claim.donor_ids or claim.go_source_ids) and claim.intakes == 'none')
            fence()
            purge_manifest.erase(client, entry, gate, fence, fence)
            require(not cancelled.is_set())
            control.finish(client, ref, token, revision(), gate)
        return True
    except Exception as error:
        reason = 'mismatch' if isinstance(error, Refused) else 'unknown'
        control.stop(client, reason, expected=epoch, failure=reason)
        metrics.safe_metric(lambda: metrics.purge_status(control.state(client)))
        raise RuntimeError('controlled recording purge stopped') from None


async def sweep(client):
    cancelled = Event()
    row = None
    try:
        while True:
            row = await run_blocking(db_executor, control.tick, client, revision())
            metrics.safe_metric(lambda: metrics.purge_status(row))
            if row['stopped'] or row['lease'] or not row['remaining']:
                return 0
            if not await run_blocking(storage_executor, execute, client, row, cancelled):
                return 0
    except asyncio.CancelledError:
        cancelled.set()
        if row and not row['stopped']:
            await run_blocking(db_executor, control.stop, client, 'timeout', expected=row['epoch'], failure='unknown')
        raise
