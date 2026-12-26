"""Metadata-only backlog totals, intent and transaction hooks. No transcript scans."""

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4
import time
import hashlib
import math

from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from google.cloud import firestore

COLLECTION = 'processing_backlog_items'
SUMMARY = 'processing_backlog'


def get_firestore_client():
    # Deferring this dependency keeps unflagged conversation imports inert.
    from database._client import get_firestore_client as client_factory

    return client_factory()


def external_write_fence(uid: str, *, firestore_client, transaction=None):
    from database.legal_holds import external_write_fence as open_fence

    return open_fence(uid, firestore_client=firestore_client, transaction=transaction)


def summary_ref(uid: str, *, firestore_client=None):
    return (
        (firestore_client or get_firestore_client())
        .collection('users')
        .document(uid)
        .collection(SUMMARY)
        .document('current')
    )


def items(uid: str, *, firestore_client=None):
    return (firestore_client or get_firestore_client()).collection('users').document(uid).collection(COLLECTION)


def read_processing_backlog_summary(uid: str) -> dict:
    """Deferred-processing summary document.

    Module-level so the Firestore read probe attributes the get to this
    function rather than a lambda or the request-memo wrapper.
    """
    return summary_ref(uid).get().to_dict() or {}


def _request_memo():
    """Load the request memo only when a backlog read or committed write needs it.

    Importing it registers Prometheus series. A fresh import of this module,
    such as the archive-filter seam, must not register those series again.
    """
    from database import fsr_read_cache

    return fsr_read_cache


def read(uid: str) -> dict:
    return _request_memo().memo(uid, 'processing_backlog_summary', lambda: read_processing_backlog_summary(uid))


def stage_transition(
    tx: Any, uid: str, conversation_id: str, existing: dict, incoming: dict, *, firestore_client=None
) -> bool:
    """Stage a summary mutation in the caller's transaction.

    Returns whether this attempt changed the summary. The caller drops the
    request memo only after that transaction commits. Clearing it here would
    let a concurrent reader refill the memo with the pre-commit document.
    """
    if 'processing_deferred' not in incoming:
        return False
    ref = items(uid, firestore_client=firestore_client).document(conversation_id)
    prior = ref.get(transaction=tx).to_dict() or {}
    row = None
    if incoming.get('processing_deferred') and not incoming.get('deleted'):
        estimate = (incoming.get('external_data') or {}).get('processing_backlog_estimate') or {}
        started = incoming.get('started_at') or incoming.get('created_at')
        row = {
            **{key: value for key, value in prior.items() if key.startswith('run_lease')},
            'started_at': started.timestamp() if isinstance(started, datetime) else 0,
            'seconds': float(estimate.get('seconds', 0)),
            'units': float(estimate.get('units', 0)),
            'queued_at': prior.get('queued_at', time.time()),
        }
    if row == prior or not row and not prior:
        return False
    tx.set(
        summary_ref(uid, firestore_client=firestore_client),
        {
            'count': firestore.Increment(int(bool(row)) - int(bool(prior))),
            'seconds': firestore.Increment((row or {}).get('seconds', 0) - prior.get('seconds', 0)),
            'units': firestore.Increment((row or {}).get('units', 0) - prior.get('units', 0)),
        },
        merge=True,
    )
    if row and not prior:
        stage_queue_rows(tx, 'processing_backlog', 'parked')
    elif prior and not row:
        stage_queue_rows(
            tx, 'processing_backlog', 'released', accepted_at=prior.get('queued_at'), disposition='released'
        )
    if row:
        tx.set(ref, row)
    else:
        tx.delete(ref)
    return True


def start(
    uid: str,
    *,
    period: str,
    remaining: float | None,
    cutoff: float,
    request_key: str,
    automatic: bool = False,
    begin: bool = True,
    trial: bool = False,
    priority_units: float = 0.0,
) -> dict:
    """Idempotent while active; every run is fenced to its chosen month and cutoff."""
    client = get_firestore_client()
    ref = summary_ref(uid)

    receipt = ref.parent.parent.collection('processing_backlog_requests').document(
        hashlib.sha256(request_key.encode()).hexdigest()
    )

    @track_queue_transaction(firestore.transactional)
    def commit(tx):
        current = ref.get(transaction=tx).to_dict() or {}
        seen = receipt.get(transaction=tx)
        if seen.exists:
            return current
        tx.create(receipt, {'period': period, 'created_at': time.time(), 'accepted': begin})
        if not begin:
            return current
        # The per-account ledger: a second trial on any subscription grants nothing.
        if trial and current.get('trial_granted_at'):
            return current
        ledger = {'trial_granted_at': time.time()} if trial else {}
        running = current.get('state') == 'processing' and current.get('period') == period
        paused = running and bool(current.get('intake_wait'))
        if running and (automatic or not paused):
            if automatic:
                # Upgrade intent may extend an earlier partial choice, without
                # replacing the lease/cursors of work already in progress.
                pending = {
                    'period': period,
                    'remaining': remaining,
                    'cutoff': cutoff,
                    'trial_grant': trial,
                    'release_priority_units': priority_units,
                }
                tx.update(ref, {'pending_upgrade': pending, **ledger})
                return {**current, 'pending_upgrade': pending}
            return current
        if paused and (current.get('reserved') or current.get('trial_grant')):
            # A tap during a wait asks intake again. It keeps a trial's own hours and any open reservation.
            tx.update(ref, {'intake_wait': {}})
            return {**current, 'intake_wait': {}}
        updates = {
            'state': 'processing',
            'period': period,
            'token': uuid4().hex,
            'cutoff': cutoff,
            'remaining': remaining,
            'lease_until': 0,
            'automatic': automatic,
            'trial_grant': trial,
            'release_priority_units': priority_units,
            **ledger,
            'pending_upgrade': {},
            'reserved': {},
            'scope_skipped': False,
            'cursor_audio': None,
            'cursor_text': None,
            'rolled_into': None,
            'intake_wait': {},
        }
        if current.get('state') != 'processing':
            stage_queue_rows(tx, 'processing_backlog_choices', 'in')
        tx.set(ref, updates, merge=True)
        return {**current, **updates}

    with external_write_fence(uid, firestore_client=client):
        result = commit(client.transaction())
    _request_memo().forget_request_reads(uid)
    return result


def roll_allowed(row: dict, *, unlimited: bool, upgrade_releases: bool) -> bool:
    """The plan side of a roll: a trial grant, or an Unlimited owner's tap or (switch on) upgrade release."""
    return bool(row.get('trial_grant') or (unlimited and (upgrade_releases or not row.get('automatic'))))


def roll(uid: str, *, period: str, cutoff: float, unlimited: bool, upgrade_releases: bool) -> dict | None:
    """Carry an owner's own earlier-month choice into ``period``; never creates one.

    The caller has just confirmed the owner's recovery spends no finite
    allowance, or that this is a trial grant. A manual choice rolls with a new
    cutoff, as does an upgrade release (it keeps ``automatic``, so it stays
    throttled). A trial grant keeps its remaining hours, cutoff and cursors. Each gets a new token (fencing out any worker
    of the old month) and the new period. A reservation carries over to finish
    under its source's idempotent claim and receipts.
    """
    client = get_firestore_client()
    ref = summary_ref(uid)

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        previous = row.get('period')
        if (
            row.get('state') != 'processing'
            # Re-checked on this read: a row promoted since the caller's read must not roll on a finite plan.
            or not roll_allowed(row, unlimited=unlimited, upgrade_releases=upgrade_releases)
            or not isinstance(previous, str)
            or previous >= period
            or row.get('lease_until', 0) > time.time()
        ):
            return None
        updates = {
            'period': period,
            'token': uuid4().hex,
            'cutoff': cutoff,
            'remaining': None,
            'pending_upgrade': {},
            'scope_skipped': False,
            'cursor_audio': None,
            'cursor_text': None,
            'lease_until': 0,
            'rolled_from': previous,
            # Consent from an earlier month: it stops if the owner later moves to a finite plan.
            'rolled_into': period,
        }
        if row.get('trial_grant'):
            for kept in ('cutoff', 'remaining', 'cursor_audio', 'cursor_text'):
                updates[kept] = row.get(kept)
        tx.update(ref, updates)
        return {**row, **updates}

    with external_write_fence(uid, firestore_client=client):
        result = commit(client.transaction())
    _request_memo().forget_request_reads(uid)
    return result


def claim(uid: str, token: str, period: str) -> str | None:
    client = get_firestore_client()
    ref = summary_ref(uid)

    @track_queue_transaction(firestore.transactional)
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get('state') != 'processing' or row.get('token') != token or row.get('period') != period:
            if row.get('state') == 'processing':
                stage_queue_rows(tx, 'processing_backlog_choices', 'noop')
            return None
        if row.get('lease_until', 0) > time.time():
            stage_queue_rows(tx, 'processing_backlog_choices', 'noop')
            return None
        lease = uuid4().hex
        tx.update(ref, {'lease': lease, 'lease_until': time.time() + 1800})
        return lease

    with external_write_fence(uid, firestore_client=client):
        result = commit(client.transaction())
    _request_memo().forget_request_reads(uid)
    return result


def checkpoint(uid: str, token: str, lease: str, updates: dict) -> bool:
    client = get_firestore_client()
    ref = summary_ref(uid)

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get('token') != token or row.get('lease') != lease or row.get('lease_until', 0) <= time.time():
            return False
        tx.update(ref, updates)
        return True

    with external_write_fence(uid, firestore_client=client):
        result = commit(client.transaction())
    _request_memo().forget_request_reads(uid)
    return result


def release_undispatched_reservation(
    uid: str, token: str, lease: str, period: str, reserved: dict, *, audio_manifest: dict | None = None
) -> dict | None:
    """Refund only a never-started excluded estimate, under choice/source fences.

    Audio provenance was decrypted by the caller; compare its entire manifest
    inside this transaction so a changed origin, lease or intent invalidates it.
    Text claim history (even expired) is ambiguous and cannot be refunded.
    Missing/legacy source shapes retain their reservation. This changes neither
    usage-ledger spend nor the source, which remains discoverable for widening.
    """
    kind, identity, units = reserved.get('kind'), reserved.get('id'), reserved.get('units')
    if (
        not uid
        or '/' in uid
        or not token
        or not lease
        or kind not in {'audio', 'text'}
        or not isinstance(identity, str)
        or not identity
        or '/' in identity
        or not isinstance(units, (int, float))
        or isinstance(units, bool)
        or not math.isfinite(units)
        or units < 0
    ):
        return None
    client = get_firestore_client()
    ref = summary_ref(uid, firestore_client=client)
    source = (
        client.collection('users')
        .document(uid)
        .collection('stt_cap_holds' if kind == 'audio' else COLLECTION)
        .document(identity)
    )

    @firestore.transactional
    def commit(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            row = ref.get(transaction=tx).to_dict() or {}
            now = time.time()
            if (
                row.get('state') != 'processing'
                or row.get('token') != token
                or row.get('lease') != lease
                or row.get('lease_until', 0) <= now
                or row.get('period') != period
                or period != datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m')
                or row.get('reserved') != reserved
                or 'remaining' not in row
            ):
                return None
            held = source.get(transaction=tx).to_dict()
            if not held:
                return None
            if kind == 'audio':
                if (
                    held != audio_manifest
                    or held.get('state') != 'held'
                    or held.get('lease_until') != 0
                    or 'lease_token' in held
                    or 'piece_plan' in held
                    or held.get('next_attempt_at') != 0
                    or any(
                        held.get(key)
                        for key in (
                            'piece_receipts',
                            'piece_ingests',
                            'processed_paths',
                            'finalized_paths',
                            'finalized',
                            'settled',
                            'failed_reconciliation',
                            'retain_audio',
                        )
                    )
                ):
                    return None
            elif (
                held.get('run_lease')
                or held.get('run_lease_until', 0) != 0
                or any(
                    type(held.get(key)) not in (int, float) or not math.isfinite(held[key]) or held[key] < 0
                    for key in ('started_at', 'queued_at', 'units')
                )
            ):
                return None
            remaining = row.get('remaining')
            if remaining is not None and (
                type(remaining) not in (int, float)
                or not math.isfinite(remaining)
                or remaining < 0
                or not math.isfinite(remaining + units)
            ):
                return None
            updates = {
                'reserved': {},
                'remaining': None if remaining is None else remaining + units,
                'scope_skipped': True,
            }
            tx.update(ref, updates)
            return updates

    result = commit(client.transaction())
    if result is not None:
        _request_memo().forget_request_reads(uid)
    return result


def finish(uid: str, token: str, lease: str, period: str) -> bool:
    """Finish one choice and consume an already-authorized same-month upgrade.

    Returns true only when a new fenced run needs scheduling. This transaction
    serializes with upgrade arrival; the old worker can never overwrite its job.
    Query/allowance failures use this same authority only when unreserved.
    """
    client = get_firestore_client()
    ref = summary_ref(uid)

    @track_queue_transaction(firestore.transactional)
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get('token') != token or row.get('lease') != lease or row.get('lease_until', 0) <= time.time():
            return False
        # A reservation may have committed even when its checkpoint response
        # was lost. Only a known completed attempt may clear it before finish.
        if row.get('reserved'):
            return False
        pending = row.get('pending_upgrade') or {}
        if pending.get('period') == period == row.get('period') and period == datetime.fromtimestamp(
            time.time(), timezone.utc
        ).strftime('%Y-%m'):
            tx.update(
                ref,
                {
                    'state': 'processing',
                    'token': uuid4().hex,
                    'cutoff': pending['cutoff'],
                    'remaining': pending['remaining'],
                    'automatic': True,
                    'trial_grant': bool(pending.get('trial_grant')),
                    'release_priority_units': pending.get('release_priority_units', 0.0),
                    'pending_upgrade': {},
                    'reserved': {},
                    'scope_skipped': False,
                    'cursor_audio': None,
                    'cursor_text': None,
                    'lease_until': 0,
                    'rolled_into': None,
                },
            )
            return True
        if row.get('scope_skipped'):
            # Exclusion retains consent, but cannot withhold an already accepted
            # same-month upgrade above. Only the transaction owns this rewind.
            tx.update(ref, {'cursor_audio': None, 'cursor_text': None, 'scope_skipped': False, 'lease_until': 0})
            return False
        if row.get('state') == 'processing':
            stage_queue_rows(tx, 'processing_backlog_choices', 'done')
        tx.update(ref, {'state': 'waiting_choice', 'pending_upgrade': {}, 'lease_until': 0})
        return False

    with external_write_fence(uid, firestore_client=client):
        result = commit(client.transaction())
    _request_memo().forget_request_reads(uid)
    return result


def remove(uid: str, identity: str) -> None:
    client = get_firestore_client()
    staged = False

    @track_queue_transaction(firestore.transactional)
    def commit(tx):
        nonlocal staged
        staged = stage_transition(tx, uid, identity, {}, {'processing_deferred': False})

    with external_write_fence(uid, firestore_client=client):
        commit(client.transaction())
    if staged:
        _request_memo().forget_request_reads(uid)


def claim_item(uid: str, identity: str) -> str | None:
    client = get_firestore_client()
    ref = items(uid).document(identity)

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if not row or row.get('run_lease_until', 0) > time.time():
            return None
        lease = uuid4().hex
        tx.update(ref, {'run_lease': lease, 'run_lease_until': time.time() + 1800})
        return lease

    with external_write_fence(uid, firestore_client=client):
        return commit(client.transaction())


def release_item(uid: str, identity: str, lease: str) -> None:
    client = get_firestore_client()
    ref = items(uid).document(identity)

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get('run_lease') == lease:
            tx.update(ref, {'run_lease_until': 0})

    with external_write_fence(uid, firestore_client=client):
        commit(client.transaction())
