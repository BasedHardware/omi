#!/usr/bin/env python3
# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/29267
"""Start one pre-screened #29267 handback. See go_handback_start.md for the private pipe contract."""

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import select
import stat
import sys
import time
from time import monotonic
from uuid import uuid4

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
    valid_cursor,
)
from utils.batch_pipeline.go_session import is_handle
from utils.rollout.runtime_percent import configure_runtime_percent

REVISION = 92
LIMIT = 32768
PAGE = 100
MAX_RECEIPTS = 4096


def validate(request, *, terminal=False, paged=False):
    revision, uid, epoch, proof, page = request
    require(type(request) is list and type(revision) is int and revision == REVISION)
    check_subject(uid, epoch)
    require(proof['owner_key'] == privacy_owner_key(uid) and type(proof['epoch']) is int and proof['epoch'] == epoch)
    stage = 'sealed_pages' if paged else ('check_ledger' if page else 'no_cursor')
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
    require(type(page) is list and len(page) <= (MAX_RECEIPTS if paged else PAGE))
    receipts = []
    previous = ''
    for row in page:
        if type(row) is not list:
            raise ValueError("refused")
        content, handle, cancelled = row
        require(valid_cursor(content) and content > previous and is_handle(handle) and type(cancelled) is bool)
        receipts.append((content, handle, cancelled))
        previous = content
    require(type(proof['committed']) is int and proof['committed'] == len(receipts))
    require(type(proof['cancelled']) is int and proof['cancelled'] == sum(r[2] for r in receipts))
    return uid, epoch, datetime.fromisoformat(proof['at']), receipts


def run(store, request, *, apply=False, terminal_screen=None, paged=False, completed=False, reclaim_after=None):
    require(not completed or (paged and not apply))
    reclaim = reclaim_after is not None
    require(not reclaim or (paged and not completed and valid_cursor(reclaim_after)))
    uid, epoch, screened, receipts = validate(request, terminal=completed or reclaim, paged=paged)
    offset = 0
    if reclaim:
        offset = [item[0] for item in receipts].index(reclaim_after) + 1
        require(offset == len(receipts) or offset % PAGE == 0)
    ref = fence.owner_reference(store, uid)
    control = read_control(store, REVISION)
    require(control['locked_by'] == 'lead')
    initial = fence.EnginePin('to_go', epoch)
    parked = fence.EnginePin('to_python', epoch)
    final = fence.EnginePin('python', epoch + 1)

    token = uuid4().hex if paged and apply else None

    def proof(generation):
        # Bind any later recovery to the same SQL set, including cancelled
        # flags and any rows that could disappear behind the saved cursor.
        value = json.dumps([uid, epoch, generation, receipts], separators=(',', ':'))
        return hashlib.sha256(value.encode()).hexdigest()

    def verify(tx, owner, pin, cursor, rows, budget=None, *, reclaiming=False):
        def get(doc):
            return doc.get(transaction=tx, timeout=2, retry=None).to_dict() or {}

        require(read_control(store, REVISION, transaction=tx) == control)
        require(fence.read_pin(owner) == pin)
        if reclaiming:
            require(pin == parked and cursor == reclaim_after)
        elif pin == parked and token:
            require(owner.get(fence.HANDBACK_LEASE, {}).get('token') == token)
        else:
            require(fence.HANDBACK_LEASE not in owner)
        if pin == final:
            require(fence.EXTERNAL_PIN not in owner)
        else:
            require(owner.get(fence.EXTERNAL_PIN) is True)
        require(CURSOR not in owner if cursor is None else owner.get(CURSOR) == cursor)
        generation = check_authority(store, uid, ref.id, tx, get, budget)
        if reclaiming:
            require(owner[fence.HANDBACK_LEASE]['proof'] == proof(generation))
        for start in range(0, len(rows), PAGE):
            ledger = {k: (handle, cancelled) for k, handle, cancelled in rows[start : start + PAGE]}
            found = set()
            refs = [sync_content_document(store.client, uid, k) for k in ledger]
            for snap in store.client.get_all(refs, transaction=tx, timeout=5, retry=None):
                require(snap.id in ledger and snap.id not in found)
                found.add(snap.id)
                if not snap.exists:
                    require(pin != final and (cursor is None or snap.id > cursor))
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

    def observe(pin, cursor=None, rows=receipts, *, reclaiming=False):
        def read(view):
            snap = ref.get(transaction=view.transaction, timeout=2, retry=None)
            owner = snap.to_dict() or {}
            if reclaiming:
                fence.require_handback_reclaim(owner, snap.read_time, cursor)
            return verify(view.transaction, owner, pin, cursor, rows, view.read_budget, reclaiming=reclaiming)

        return store.run_read_only(read)

    first_pin = parked if reclaim else initial
    generation = observe(final if completed else first_pin, reclaim_after, reclaiming=reclaim)
    require(0 <= (datetime.now(timezone.utc) - screened).total_seconds() <= 120)
    if not apply:
        return 'complete' if completed else 'eligible'

    if not callable(terminal_screen):
        raise ValueError("refused")

    def refresh():
        nonlocal screened
        requested = datetime.now(timezone.utc)
        subject, version, at, page = validate(terminal_screen(), terminal=True, paged=paged)
        require((subject, version, page) == (uid, epoch, receipts))
        require(screened < at and requested <= at <= datetime.now(timezone.utc))
        if paged:
            screened = at

    def step(before, cursor, expected, after, next_cursor, rows):
        reclaiming = reclaim and expected is None

        def check_seal(after_id):
            require(expected == [] and after_id == (cursor or ''))
            refresh()

        def guard(tx, owner, page):
            require(page == expected)
            require(verify(tx, owner, before, cursor, rows, reclaiming=reclaiming) == generation)
            require(0 <= (datetime.now(timezone.utc) - screened).total_seconds() <= 120)

        time.sleep(2)
        require(observe(before, cursor, rows, reclaiming=reclaiming) == generation)
        require(0 <= (datetime.now(timezone.utc) - screened).total_seconds() <= 120)
        try:
            if expected is None:
                result = fence.park_external_go_owner(
                    store,
                    uid,
                    operator_check=guard,
                    operator_token=token,
                    operator_proof=proof(generation) if token else None,
                    reclaim_after=reclaim_after,
                )
            else:
                result = fence.finish_external_go_handback(
                    store, uid, epoch, operator_check=guard, before_release=check_seal, operator_token=token
                )
        finally:
            # An uncertain reply may follow a committed write. Never retry it.
            require(observe(after, next_cursor, rows) == generation)
        require(result == after)

    step(first_pin, reclaim_after, None, parked, reclaim_after, receipts)
    cursor = reclaim_after
    for start in range(offset, len(receipts), PAGE):
        # Read back the previous cursor too. The full set is checked at
        # selection, park and release, not once per page (quadratic reads).
        page = receipts[start : start + PAGE]
        rows = receipts[max(0, start - 1) : start + len(page)]
        step(parked, cursor, page, parked, page[-1][0], rows)
        cursor = page[-1][0]
        if paged and (start == offset or (datetime.now(timezone.utc) - screened).total_seconds() >= 45):
            refresh()
    step(parked, cursor, [], final, None, receipts)
    return 'complete'


def frame(fd, limit=LIMIT):
    # Read directly from the pipe so that a partial line cannot evade the timeout.
    deadline = monotonic() + 60
    raw = bytearray()
    while b'\n' not in raw:
        remaining = deadline - monotonic()
        require(remaining > 0 and select.select([fd], [], [], remaining)[0])
        chunk = os.read(fd, limit + 1 - len(raw))
        require(chunk)
        raw.extend(chunk)
        require(len(raw) <= limit)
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
