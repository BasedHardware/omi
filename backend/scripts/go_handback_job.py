# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/29267
"""One private, approved import. The Release host owns its connections and audit CAS."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
import signal
import sys
import time
from uuid import uuid4

from google.cloud import firestore

from database import batch_engine_pin as pins
from database.batch_pipeline_privacy import privacy_owner_key
from database.sync_content_documents import sync_content_document
from scripts import go_handback_seal as sql
from scripts.go_handback_continue import CURSOR, read_control, require, valid_cursor
from scripts.go_handback_job_preflight import check
from scripts.go_handback_pages import metadata
from scripts.go_handback_screen import ReconciliationRequired, exclusive
from scripts.go_handback_start import MAX_RECEIPTS, PAGE, REVISION
from utils.batch_pipeline.go_session import is_handle


@contextmanager
def bounded():
    # No second transaction attempt. A lost reply needs independent reconciliation.
    require(signal.getitimer(signal.ITIMER_REAL) == (0, 0))
    signal.alarm(13)
    try:
        yield
    finally:
        signal.alarm(0)


def summary(row: sql.OwnerSnapshot, epoch):
    require(row['active'] is False)
    require(type(row['privacy_generation']) is int and row['privacy_generation'] >= 0)
    require(type(row['binding']) is bytes and row['binding'])
    require(valid_cursor(row['digest']))
    counts = row['chunks_by_status']
    require(type(counts) is dict and all(type(v) is int and v >= 0 for v in counts.values()))
    require(not counts.get('pending') and not counts.get('reserved'))
    seal = row['sealed_through']
    require(seal is None or (type(seal) is int and 0 < seal <= epoch))
    rows = row['receipts']
    require(type(rows) is list and len(rows) <= MAX_RECEIPTS)
    previous = ''
    for key, handle, cancelled in rows:
        if not isinstance(key, str) or not isinstance(handle, str):
            raise ValueError('invalid metadata')
        require(valid_cursor(key) and key > previous and is_handle(handle) and type(cancelled) is bool)
        previous = key
    return {key: row[key] for key in ('chunks_by_status', 'privacy_generation', 'receipts', 'digest')}


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def ledger(store, tx, uid, epoch, rows):
    existing = []
    for offset in range(0, len(rows), PAGE):
        batch = {k: (h, c) for k, h, c in rows[offset : offset + PAGE]}
        refs = [sync_content_document(store.client, uid, k) for k in batch]
        for snap in store.client.get_all(
            refs, transaction=tx, field_paths=pins.JOB_RECEIPT_FIELDS, timeout=5, retry=None
        ):
            handle, cancelled = batch.pop(snap.id)
            if not snap.exists:
                continue
            data = snap.to_dict()
            require(data.get('engine') == 'go' and type(data.get('engine_epoch')) is int)
            require(data['engine_epoch'] == epoch and data.get('job_id') == handle)
            require(data.get('status') == ('owner_cancelled' if cancelled else 'go_session_receipt'))
            existing.append(snap.id)
        require(not batch)
    return sorted(existing)


def _transfer(store, conn, host, approval, groups, role):
    uid, epoch = approval.owner
    ref = pins.owner_reference(store, uid)
    token = uuid4().hex
    initial, parked, final = (
        pins.EnginePin('to_go', epoch),
        pins.EnginePin('to_python', epoch),
        pins.EnginePin('python', epoch + 1),
    )
    prior = approval.prior is not None
    cursor = approval.reclaim_after or ''
    deadline = approval.expires
    started = time.monotonic()
    activity = None

    def gate():
        now = time.time()
        require(deadline - now > 20 and time.monotonic() - started < 860)
        check(approval, host.inventory(), groups, os.environ, project=role[0], account=role[1], now=int(now))

    gate()
    before = sql.inspect_owner(conn, uid, epoch)
    if before['active'] is True and not prior:
        return 'deferred'
    baseline = summary(before, epoch)
    rows = before['receipts']
    require(len(rows) == approval.count)
    if cursor:
        require(before['sealed_through'] == epoch)
    offset = 0 if not cursor else [r[0] for r in rows].index(cursor) + 1
    require(offset == len(rows) or offset % PAGE == 0)

    limit = datetime.fromtimestamp(deadline, timezone.utc)
    saved = json.loads(host.read_backup(approval.prior)) if prior else None
    original_ids = None if saved is None else set(saved['existing'])
    expected_ids = None if original_ids is None else original_ids.union(row[0] for row in rows[:offset])
    proof = None

    def verify(tx, owner, pin, after, *, original=False):
        require(read_control(store, REVISION, transaction=tx)['locked_by'] == 'lead')
        require(pins.read_pin(owner) == pin)
        require(owner.get(CURSOR) == (after or None) and (CURSOR in owner) == bool(after))
        if pin == final:
            require(pins.EXTERNAL_PIN not in owner)
        else:
            require(owner.get(pins.EXTERNAL_PIN) is True)
        lease = owner.get(pins.HANDBACK_LEASE)
        if pin == parked:
            require(lease['seal_only'] is True and type(lease['epoch']) is int and lease['epoch'] == epoch)
            if original:
                if saved is None:
                    raise ValueError('missing audited prior')
                require(prior and lease['until'].timestamp() <= time.time())
                require(lease['token'] == saved['token'] and lease['proof'] == saved['proof'])
                require(lease['until'] == datetime.fromtimestamp(saved['until'], timezone.utc))
            else:
                require(lease['token'] == token and lease['proof'] == proof and lease['until'] == limit)
        else:
            require(pins.HANDBACK_LEASE not in owner)
        require(pins.read_seal_only_authority(store.client, tx, uid) == before['privacy_generation'])
        seen = ledger(store, tx, uid, epoch, rows)
        if expected_ids is not None:
            require(seen == sorted(expected_ids))
        observed = host.idle_generation(approval, tx)
        if activity is not None:
            require(observed == activity and type(observed) is int)
        gate()
        return observed, seen

    def observe(pin, after, *, original=False):
        def read(view):
            snap = ref.get(transaction=view.transaction, field_paths=pins.JOB_OWNER_FIELDS, timeout=2, retry=None)
            return verify(view.transaction, snap.to_dict() or {}, pin, after, original=original)

        return store.run_read_only(read)

    source = parked if prior else initial
    activity, existing = observe(source, cursor, original=True)
    if activity is None and not prior:
        return 'deferred'
    require(type(activity) is int and activity >= 0)
    if original_ids is None:
        original_ids = set(existing)
        expected_ids = set(existing)
    evidence = dict(
        owner=privacy_owner_key(uid),
        epoch=epoch,
        activity=activity,
        counts_pin=approval.counts_pin,
        existing=sorted(original_ids),
        **baseline
    )
    proof = hashlib.sha256(encode(evidence)).hexdigest()
    backup = encode(
        dict(
            evidence=evidence,
            seal=before['sealed_through'],
            engine=source.engine,
            cursor=cursor,
            existing=sorted(original_ids),
            token=token,
            proof=proof,
            until=deadline,
            prior=approval.prior,
        )
    )
    if saved is not None:
        require(saved['evidence'] == evidence and saved['proof'] == proof)
        require(before['sealed_through'] in (saved['seal'], epoch))
    gate()
    # Atomic compare and consume of this exact approved attempt and its private
    # preimage. No owner changes are allowed until it has been read back.
    require(host.claim_once(approval, backup) is True)
    require(host.read_backup(approval.attempt) == backup)

    def park_guard(tx, owner, page):
        require(page is None)
        require(verify(tx, owner, source, cursor, original=True)[1] == existing)
        require(fence.held(approval, limit) is True)

    # Hold a one-shot, pessimistic read-write transaction across the SQL
    # commit. Also require the shared writer fence, including activity outside
    # Firestore. A read-only transaction would release us with just a snapshot.
    @firestore.transactional
    def seal(tx):
        def check_parked():
            snap = ref.get(transaction=tx, field_paths=pins.JOB_OWNER_FIELDS, timeout=2, retry=None)
            verify(tx, snap.to_dict() or {}, parked, cursor)
            return fence.held(approval, limit) is True

        result = sql.seal_owner(conn, uid, epoch, before, limit, check_parked=check_parked)
        require(fence.held(approval, limit) is True)
        return result

    with host.writer_fence(approval, limit) as fence:
        require(fence.held(approval, limit) is True)
        with sql.frozen_owner(conn, uid, epoch, before, limit, before_park=True) as current, bounded():
            require(summary(current, epoch) == baseline and current['sealed_through'] == before['sealed_through'])
            pins.advance_seal_only_handback(
                store,
                uid,
                epoch,
                cursor,
                None,
                token=token,
                proof=proof,
                guard=park_guard,
                reclaim_after=approval.reclaim_after,
                until=limit,
            )
        observe(parked, cursor)
        gate()

        with bounded():
            require(fence.held(approval, limit) is True)
            sealed = seal(store.client.transaction(max_attempts=1))
        require(fence.held(approval, limit) is True)

    def compare(row):
        require(row['sealed_through'] == epoch and summary(row, epoch) == baseline)

    compare(sealed)
    if expected_ids is None:
        raise ValueError('missing initial receipt set')
    for pos in range(offset, len(rows) + PAGE, PAGE):
        part = rows[pos : pos + PAGE]
        expected = [tuple(row) for row in part]

        def guard(tx, owner, page):
            require(page == expected)
            verify(tx, owner, parked, cursor)

        gate()
        with sql.frozen_owner(conn, uid, epoch, sealed, limit) as current, bounded():
            compare(current)
            pins.advance_seal_only_handback(store, uid, epoch, cursor, expected, token=token, guard=guard)
            if part:
                cursor = part[-1][0]
                expected_ids.update(row[0] for row in part)
        observe(parked if part else final, cursor if part else '')
    compare(sql.inspect_owner(conn, uid, epoch))

    # A second, independently opened connection and Firestore read transaction.
    def read_back():
        gate()
        reader = host.fresh_reader()
        require(reader is not conn)
        with exclusive(reader):
            compare(sql.inspect_owner(reader, uid, epoch))
            require(observe(final, '')[1] == [row[0] for row in rows])
            require(host.mark_verified_once(approval, proof) is True)
        return 'verified'

    return read_back


def execute(store, conn, host, approval, groups):
    """Called only by the trusted private controller. No ordinary seal or HTTP route."""
    try:
        require(__debug__ and not sys.gettrace() and not sys.getprofile())
        require(store.namespace == 'batch_pipeline_prod' and store.client.project == 'based-hardware')
        require(store.client._database == 'omi-uc1')
        with exclusive(conn):
            role = metadata('project/project-id'), metadata('instance/service-accounts/default/email')
            result = _transfer(store, conn, host, approval, groups, role)
        return result() if callable(result) else result
    except (Exception, KeyboardInterrupt):
        raise ReconciliationRequired('stop and inspect private handback records before any further action') from None
