"""Renewable token leases shared by builder and foreground/background writers."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4
from contextlib import contextmanager
import logging
import threading
from time import monotonic
from google.cloud import firestore
from config.refactor_modes import default_on
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.transcript_pointer import run_preloaded_transaction_with_contention_retry
from database._client import get_firestore_client
from database.firestore_write_probe import lease_bookkeeping
from utils.conversations.v3 import Conflict

LEASE_SECONDS = 240
LEASE_COLLECTION = 'conversation_v3_leases'
logger = logging.getLogger(__name__)
# A commit whose reply was lost runs its transaction again. A claim must then recognise its own
# token, or the holder is refused and the lease stands for its full life with nobody working.


def lease_ref(client, uid, key):
    return client.collection('users').document(uid).collection(LEASE_COLLECTION).document(key)


def _read_claim_state(client, tx, uid, ref):
    deletion_ref = account_deletion_document(uid, firestore_client=client)
    snapshots = {snap.reference.path: snap for snap in client.get_all([deletion_ref, ref], transaction=tx)}
    deletion = snapshots.get(deletion_ref.path)
    if deletion is None or account_deletion_marker_blocks_access(
        marker_exists=deletion.exists,
        raw_status=(deletion.to_dict() or {}).get('wipe_status') if deletion.exists else None,
    ):
        raise Conflict('account_deletion')
    lease = snapshots.get(ref.path)
    if lease is None:
        raise Conflict('lease_state_unavailable')
    return lease.to_dict() or {}


def acquire(uid, key, *, promote_llm=False, on_promote=None, now=None, firestore_client=None):
    client = firestore_client or get_firestore_client()
    now = now or datetime.now(timezone.utc)
    token = uuid4().hex
    ref = lease_ref(client, uid, key)

    @firestore.transactional
    def claim(tx):
        row = _read_claim_state(client, tx, uid, ref)
        if row.get('token') == token:
            return token
        if row.get('until') and row['until'] > now:
            if not (promote_llm and row.get('llm_preemptible') is True):
                return None
            if on_promote is not None:
                on_promote(client, tx)
        row.pop('llm_preemptible', None)
        tx.set(ref, {**row, 'token': token, 'until': now + timedelta(seconds=LEASE_SECONDS)})
        return token

    with lease_bookkeeping(LEASE_COLLECTION):  # SCA-6050: tells lease-only deliveries from work
        return run_preloaded_transaction_with_contention_retry(client, claim)


def acquire_observed(uid, key, *, gate=None, now=None, firestore_client=None):
    """Take the lease like ``acquire`` and hand back the lease document the claim read.

    Returns ``(token, row, refusal)``. ``gate(row)`` runs on the document inside the claim, before the
    held check; a non-None answer is returned as ``refusal`` and nothing is written (``token`` is None).
    A lease someone else holds answers ``(None, row, None)``. On success ``row`` is the document as
    written, so the caller needs no second read of it.
    """
    client = firestore_client or get_firestore_client()
    now = now or datetime.now(timezone.utc)
    token = uuid4().hex
    ref = lease_ref(client, uid, key)

    @firestore.transactional
    def claim(tx):
        row = _read_claim_state(client, tx, uid, ref)
        if row.get('token') == token:
            return token, row, None
        refusal = gate(row) if gate is not None else None
        if refusal is not None:
            return None, row, refusal
        if row.get('until') and row['until'] > now:
            return None, row, None
        row.pop('llm_preemptible', None)
        row = {**row, 'token': token, 'until': now + timedelta(seconds=LEASE_SECONDS)}
        tx.set(ref, row)
        return token, row, None

    with lease_bookkeeping(LEASE_COLLECTION):  # SCA-6050: tells lease-only deliveries from work
        return run_preloaded_transaction_with_contention_retry(client, claim)


def release(uid, key, token, *, firestore_client=None):
    client = firestore_client or get_firestore_client()
    ref = lease_ref(client, uid, key)

    @firestore.transactional
    def finish(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if token and row.get('token') == token:
            tx.update(ref, {'until': datetime.now(timezone.utc), 'token': None})

    with lease_bookkeeping(LEASE_COLLECTION):  # SCA-6050: tells lease-only deliveries from work
        run_preloaded_transaction_with_contention_retry(client, finish)


def held(uid, key, *, now=None, firestore_client=None):
    """True while some writer holds this lease (read only)."""
    client = firestore_client or get_firestore_client()
    row = lease_ref(client, uid, key).get().to_dict() or {}
    return bool(row.get('token') and row.get('until') and row['until'] > (now or datetime.now(timezone.utc)))


def require_current(uid, key, token, *, firestore_client=None):
    client = firestore_client or get_firestore_client()
    row = lease_ref(client, uid, key).get().to_dict() or {}
    require_current_row(row, token, datetime.now(timezone.utc))


def require_current_row(row, token, now):
    if row.get('token') != token or not row.get('until') or row['until'] <= now:
        raise Conflict('lease_lost')


def go_chase_allowed(uid, cid):
    if not default_on('GO_RECORD_SEAL'):
        return False
    client = get_firestore_client()
    lease = lease_ref(client, uid, 'builder').get().to_dict() or {}
    if go_recovery_blocked(lease):
        return False
    source = client.collection('users').document(uid).collection('conversations').document(cid).get().to_dict() or {}
    return source.get('go_record_chase') is True and not source.get('deleted')


def go_recovery_blocked(lease):
    # A retry can retire its own park. Explicit SCA-11246 holds survive expiry.
    until = lease.get('v3_backoff_until')
    if until is not None and (
        not isinstance(until, datetime) or until.tzinfo is None or until > datetime.now(timezone.utc)
    ):
        return True
    return any(
        lease.get(key) for key in ('v3_blocked_head', 'v3_size_quarantine', 'v3_set_aside_reason', 'paused', 'guarded')
    )


def check_go_recovery(lease, documents):
    if any(doc.get('go_record_chase') for doc in documents) and go_recovery_blocked(lease):
        raise Conflict('source_changed')


def mark_llm_preemptible(uid, key, token, preemptible, *, firestore_client=None):
    """Limit takeover to the paid call and discard a result if foreground took over."""
    client = firestore_client or get_firestore_client()
    ref = lease_ref(client, uid, key)

    @firestore.transactional
    def finish(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get('token') != token or not row.get('until') or row['until'] <= datetime.now(timezone.utc):
            raise Conflict('lease_lost')
        tx.update(ref, {'llm_preemptible': preemptible})

    with lease_bookkeeping(LEASE_COLLECTION):  # SCA-6050: tells lease-only deliveries from work
        run_preloaded_transaction_with_contention_retry(client, finish)


def renew(uid, key, token, *, firestore_client=None):
    client = firestore_client or get_firestore_client()
    ref = lease_ref(client, uid, key)

    @firestore.transactional
    def extend(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        now = datetime.now(timezone.utc)
        if row.get('token') != token or not row.get('until') or row['until'] <= now:
            raise Conflict('lease_lost')
        tx.update(ref, {'until': now + timedelta(seconds=LEASE_SECONDS)})

    with lease_bookkeeping(LEASE_COLLECTION):  # SCA-6050: tells lease-only deliveries from work
        run_preloaded_transaction_with_contention_retry(client, extend)


@contextmanager
def keepalive(uid, key, token, *, firestore_client=None, max_seconds: int | None = 900):
    """Own and join the heartbeat of a synchronous writer."""
    stop = threading.Event()
    deadline = monotonic() + max_seconds if max_seconds is not None else None
    client_args = {'firestore_client': firestore_client} if firestore_client is not None else {}

    def heartbeat():
        failures, delay = 0, LEASE_SECONDS / 3
        while not stop.wait(delay):
            if deadline is not None and monotonic() >= deadline:
                return
            try:
                renew(uid, key, token, **client_args)
                failures, delay = 0, LEASE_SECONDS / 3
            except Exception as exc:
                # Persistence still checks the token and expiry. A transient
                # read fault must not cancel a paid call while its lease holds.
                logger.warning('event=v3_lease_renewal outcome=error exception_type=%s', type(exc).__name__)
                failures += 1
                if isinstance(exc, Conflict) or failures >= 3:
                    return
                delay = 2 ** (failures - 1)

    worker = threading.Thread(target=heartbeat, name='v3-writer-lease', daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()
