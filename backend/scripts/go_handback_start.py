#!/usr/bin/env python3
# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/29267
"""Start one pre-screened #29267 handback. See go_handback_start.md for the private pipe contract."""

from datetime import datetime, timezone
import json
import logging
import os
import select
import stat
import sys
import time
from time import monotonic

from database import batch_engine_pin as fence
from database.batch_pipeline_privacy import privacy_owner_key
from database.sync_content_documents import sync_content_document
from scripts.go_handback_continue import (
    CURSOR,
    check_authority,
    check_subject,
    production_store,
    read_control,
    require,
    require_not_admitting,
    valid_cursor,
)
from utils.batch_pipeline.go_session import is_handle
from utils.rollout.runtime_percent import configure_runtime_percent

LIMIT = 32768


def validate(request, *, terminal=False, revision=None):
    """The ramp revision comes from the signed request and is compared with the live one in read_control."""
    require(type(request) is list and len(request) == 5)
    request_revision, uid, epoch, proof, page = request
    require(type(request_revision) is int and request_revision > 0 and revision in (None, request_revision))
    check_subject(uid, epoch)
    require(proof['owner_key'] == privacy_owner_key(uid) and type(proof['epoch']) is int and proof['epoch'] == epoch)
    stage = 'check_ledger' if page else 'no_cursor'
    require(proof['stage'] == (stage if terminal else 'needs_park') and proof['sql_clear'] is True)
    require(proof['refused'] is False and proof['erased'] is False)
    seal = proof['sealed_through']
    # SealEpoch uses GREATEST. A previous positive watermark is normal at
    # initial selection. Only a fresh exact SQL watermark allows release.
    require(seal is None or (type(seal) is int and 0 < seal <= epoch))
    if terminal:
        require(seal == epoch)
    for key in ('chunks', 'publish', 'summary', 'purges', 'uncommitted'):
        require(type(proof[key]) is int and proof[key] == 0)
    require(type(page) is list and len(page) <= 100)
    receipts = []
    previous = ''
    for row in page:
        require(type(row) is list)
        content, handle, cancelled = row
        require(valid_cursor(content) and content > previous and is_handle(handle) and type(cancelled) is bool)
        receipts.append((content, handle, cancelled))
        previous = content
    require(type(proof['committed']) is int and proof['committed'] == len(receipts))
    require(type(proof['cancelled']) is int and proof['cancelled'] == sum(r[2] for r in receipts))
    return uid, epoch, datetime.fromisoformat(proof['at']), receipts


def run(store, request, *, apply=False, terminal_screen=None):
    uid, epoch, screened, receipts = validate(request)
    revision = request[0]
    ref = fence.owner_reference(store, uid)
    control = read_control(store, revision)
    require(control['locked_by'] == 'lead')
    require_not_admitting(store, uid, control)
    initial = fence.EnginePin('to_go', epoch)
    parked = fence.EnginePin('to_python', epoch)
    final = fence.EnginePin('python', epoch + 1)
    ledger = {k: (handle, cancelled) for k, handle, cancelled in receipts}

    def verify(tx, owner, pin, cursor, budget=None):
        def get(doc):
            return doc.get(transaction=tx, timeout=2, retry=None).to_dict() or {}

        require(read_control(store, revision, transaction=tx) == control)
        require_not_admitting(store, uid, control)
        require(fence.read_pin(owner) == pin)
        if pin == final:
            require(fence.EXTERNAL_PIN not in owner)
        else:
            require(owner.get(fence.EXTERNAL_PIN) is True)
        require(CURSOR not in owner if cursor is None else owner.get(CURSOR) == cursor)
        generation = check_authority(store, uid, ref.id, tx, get, budget)
        found = set()
        if ledger:
            refs = [sync_content_document(store.client, uid, k) for k in ledger]
            for snap in store.client.get_all(refs, transaction=tx, timeout=5, retry=None):
                require(snap.id in ledger and snap.id not in found)
                found.add(snap.id)
                if not snap.exists:
                    require(pin != final and cursor is None)
                    continue
                data = snap.to_dict()
                handle, cancelled = ledger[snap.id]
                require(
                    data.get('engine') == 'go'
                    and type(data.get('engine_epoch')) is int
                    and data['engine_epoch'] == epoch
                    and data.get('job_id') == handle
                    and data.get('status') == ('owner_cancelled' if cancelled else 'go_session_receipt')
                )
            require(found == ledger.keys())
        return generation

    def observe(pin, cursor=None):
        def read(view):
            owner = ref.get(transaction=view.transaction, timeout=2, retry=None).to_dict() or {}
            return verify(view.transaction, owner, pin, cursor, view.read_budget)

        return store.run_read_only(read)

    generation = observe(initial)
    require(0 <= (datetime.now(timezone.utc) - screened).total_seconds() <= 120)
    if not apply:
        return 'eligible'

    require(callable(terminal_screen))

    def step(before, cursor, expected, after, next_cursor):
        def check_seal(after_id):
            require(expected == [] and after_id == (cursor or ''))
            requested = datetime.now(timezone.utc)
            subject, version, at, page = validate(terminal_screen(), terminal=True, revision=revision)
            require((subject, version, page) == (uid, epoch, receipts))
            require(screened < at and requested <= at <= datetime.now(timezone.utc))

        def guard(tx, owner, page):
            require(page == expected)
            require(verify(tx, owner, before, cursor) == generation)
            require(0 <= (datetime.now(timezone.utc) - screened).total_seconds() <= 120)

        time.sleep(2)
        require(observe(before, cursor) == generation)
        try:
            if expected is None:
                result = fence.park_external_go_owner(store, uid, operator_check=guard)
            else:
                result = fence.finish_external_go_handback(
                    store, uid, epoch, operator_check=guard, before_release=check_seal
                )
        finally:
            # An uncertain reply may follow a committed write. Never retry it.
            require(observe(after, next_cursor) == generation)
        require(result == after)

    step(initial, None, None, parked, None)
    cursor = None
    if receipts:
        cursor = receipts[-1][0]
        step(parked, None, receipts, parked, cursor)
    step(parked, cursor, [], final, None)
    return 'complete'


def frame(fd):
    # Read directly from the pipe so that a partial line cannot evade the timeout.
    deadline = monotonic() + 60
    raw = bytearray()
    while b'\n' not in raw:
        remaining = deadline - monotonic()
        require(remaining > 0 and select.select([fd], [], [], remaining)[0])
        chunk = os.read(fd, LIMIT + 1 - len(raw))
        require(chunk)
        raw.extend(chunk)
        require(len(raw) <= LIMIT)
    require(raw.index(b'\n') == len(raw) - 1)
    return json.loads(raw)


def main(argv, pipe):
    try:
        require(argv in ((), ('--apply-canary',)) and stat.S_ISFIFO(os.fstat(pipe.fileno()).st_mode))
        fd = pipe.fileno()
        request = frame(fd)

        def confirm():
            print('outcome=verify_seal', flush=True)
            return frame(fd)

        if argv:
            configure_runtime_percent()
        outcome = run(production_store(), request, apply=bool(argv), terminal_screen=confirm)
    except (Exception, KeyboardInterrupt):
        outcome = 'stopped'
    print(f'outcome={outcome}', flush=True)
    return int(outcome == 'stopped')


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    sys.exit(main(tuple(sys.argv[1:]), sys.stdin.buffer))
