"""Exact file ownership through the same batch transaction as phone claims."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from threading import Barrier
from unittest.mock import Mock

import pytest

from config import mobile_late_upload
from database import batch_engine_pin as pins, mobile_late_admission as late
from database.batch_pipeline_intake import admit
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_purge import INTAKE_RECORD_WAL_KINDS, row_belongs, row_references
from database.batch_pipeline_projection_usage import commit_usage
from database.batch_pipeline_store import FirestoreStore
from database.mobile_late_identity import MobileWalConflict, available, reserve, reserve_standard
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreTransaction
from tests.unit.test_batch_pipeline_intake import (
    cohort as cohort,
    one_unit,
    proposal,
    upload_arguments,
    vad_intake as vad_intake,
)
from tests.unit.test_mobile_late_upload import JOB, PROOF, REQ, SESSION, closed as closed, store as store
from utils.batch_pipeline import go_session, go_session_intake, intake, record_retry_partial as retry
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.content_id import compute_sync_content_ids, sync_content_id_from_claims

UID, CID, SID = 'synthetic', 'capture', 'phone'
A, B, C, AB, BC = (ch * 64 for ch in 'abcde')


@pytest.fixture
def ledger(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'true')
    return FirestoreStore('batch_pipeline_dev', firestore_client=StrictFirestore({}))


def test_failed_capture_can_retry_without_redirect_or_renewal(ledger):
    assert ledger.run(lambda tx: reserve(tx, UID, CID, SID, AB, [A, B]))
    before = deepcopy(ledger.client.rows)
    assert ledger.run(lambda tx: reserve(tx, UID, CID, SID, AB, (B, A)))
    assert ledger.run(lambda tx: reserve(tx, UID, CID, SID, A, [A]))
    assert ledger.run(lambda tx: available(tx, UID, A, [A], cid=CID, sid=SID))
    assert not ledger.run(lambda tx: available(tx, UID, B, [B]))
    assert not ledger.run(lambda tx: available(tx, UID, BC, [B, C], cid=CID))
    for cid, sid in [('other', SID), (CID, 'other'), ('other', 'other')]:
        assert not ledger.run(lambda tx: reserve(tx, UID, cid, sid, AB, [A, B]))
        assert not ledger.run(lambda tx: reserve(tx, UID, cid, sid, BC, [B, C]))
    assert ledger.client.rows == before
    assert ledger.run(lambda tx: available(tx, UID, C, [C]))


@pytest.mark.parametrize('key', [B, AB])
@pytest.mark.parametrize('table', ['content', 'intakes'])
@pytest.mark.parametrize('receipt', [{}, {'status': 'completed'}, {'engine': 'go'}])
def test_any_prior_receipt_refuses_entire_bundle(ledger, table, key, receipt):
    path = f'{UID}/{key}' if table == 'content' else 'bp_' + key
    ledger.run(lambda tx: tx.put(table, path, receipt))
    before = deepcopy(ledger.client.rows)
    assert not ledger.run(lambda tx: reserve(tx, UID, CID, SID, AB, [A, B]))
    assert ledger.client.rows == before


def test_independent_owners_and_standard_purge(ledger, monkeypatch):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-only')
    for uid in (UID, 'second'):
        key = sync_content_id_from_claims(uid, [('unit.bin', A)])
        assert ledger.run(lambda tx: reserve(tx, uid, CID, SID, key, [key]))
    assert len(ledger.client.rows) == 2
    for (table, key), row in ledger.client.rows.items():
        assert table == 'batch_pipeline_dev_intakes' and not key.startswith('bp_')
        assert row['owner_key'] in {privacy_owner_key(UID), privacy_owner_key('second')}
        assert row_belongs(row, CID) and not row_belongs(row, 'other') and not row_references(row)
        assert row['kind'] not in INTAKE_RECORD_WAL_KINDS
        assert set(row) == {'kind', 'owner_key', 'conversation_id', 'recording_session_id', 'expires_at'}


@pytest.mark.parametrize('files', [None, [], [A], [A, A], [AB, B], ['bad', B], [f'{i:064x}' for i in range(21)]])
def test_invalid_file_proof(ledger, files):
    assert not ledger.run(lambda tx: reserve(tx, UID, CID, SID, AB, files))
    assert not ledger.run(lambda tx: available(tx, UID, AB, files))
    assert not ledger.client.rows


def test_disabled_never_touches_store(monkeypatch):
    monkeypatch.delenv('MOBILE_LATE_UPLOAD_ENABLED', raising=False)
    tx = Mock()
    assert available(tx, UID, A, None)
    assert not reserve(tx, UID, CID, SID, A, [A])
    reserve_standard(tx, Mock(), (A,))
    assert not tx.mock_calls


def test_empty_existing_binding_is_not_absence(ledger):
    assert ledger.run(lambda tx: reserve(tx, UID, CID, SID, B, [B]))
    next(iter(ledger.client.rows.values())).clear()
    before = deepcopy(ledger.client.rows)
    assert not ledger.run(lambda tx: reserve(tx, UID, CID, SID, AB, [A, B]))
    assert not ledger.run(lambda tx: available(tx, UID, B, [B], cid=CID, sid=SID))
    assert ledger.client.rows == before


def test_one_wal_cannot_claim_two_valid_sessions(closed):
    rows = closed.client.rows
    session = deepcopy(rows[SESSION])
    session.update(conversation_id='other', recording_session_id='second', lifecycle_phase='discarded')
    session.pop('capture_end', None)
    session['mobile_late_upload'].update(conversation_id='other', reason='empty_closed')
    rows[SESSION[:-1] + ('second',)] = session
    second = dict(REQ, cid='other', session_id='second')
    assert late.prepare(closed, **REQ)
    before = deepcopy(rows)
    assert not late.prepare(closed, **second)
    assert rows == before
    assert late.prepare(closed, **dict(second, content_id=A))


@pytest.mark.parametrize('order', ['late', 'standard', 'pending', 'parallel'])
@pytest.mark.parametrize('bundle', [False, True])
def test_one_admission_across_late_and_standard(closed, monkeypatch, order, bundle):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_UID_ALLOWLIST', UID)
    monkeypatch.setattr('database.batch_pipeline_store.service_frontier', lambda *args, **kwargs: 0.0)
    works, binding = proposal()
    works = [replace(works[0], owner_id=UID)]
    key = REQ['content_id']
    assert isinstance(key, str)
    binding = replace(binding, owner_id=UID, content_id=AB if bundle else key)
    ids = (A, key) if bundle else (key,)

    # The fixture checks read-before-write. Its lock supplies transaction isolation.
    def standard():
        try:
            with closed.client.lock:
                outcome = admit(
                    closed,
                    works,
                    binding,
                    100,
                    namespace=closed.namespace,
                    mobile_wal_ids=ids,
                    intake=dict(lane='fresh', total_files=len(ids), owner_id=UID, content_id=binding.content_id),
                )
            return outcome['outcome'] == 'batch'
        except MobileWalConflict:
            return False

    def delayed():
        with closed.client.lock:
            candidate = late.prepare(closed, **REQ)
        with closed.client.lock:
            return bool(candidate and retry.commit(closed, candidate, **PROOF))

    if order == 'parallel':
        start = Barrier(2)

        def competing(call):
            start.wait(timeout=5)
            return call()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(competing, [standard, delayed]))
        assert sum(results) == 1
    elif order == 'pending':
        candidate = late.prepare(closed, **REQ)
        assert candidate and not standard()
        assert retry.commit(closed, candidate, **PROOF)
    elif order == 'late':
        assert delayed() and not standard()
    else:
        assert standard() and standard() and not delayed()
    jobs = [address for address in closed.client.rows if address[0] == 'batch_pipeline_dev_jobs']
    assert len(jobs) == 1
    assert not any('hourly_usage' in path for path in closed.client.rows)
    # Project seven synthetic seconds twice against the winner's ledger.
    job = closed.client.rows[jobs[0]]
    owner = job['record_content_id'] if JOB in jobs else job['projection_binding']['content_id']
    winner = replace(binding, content_id=owner)
    ledger = {}
    accounting = {'hour': '2026-12-01-00', 'updates': {'transcription_seconds': 7}}
    tx = Mock()
    tx.update.side_effect = lambda ref, patch: ledger.update(patch)
    queue = Mock()
    for now in (100, 101):
        commit_usage(closed.client, tx, owner, ledger, winner, accounting, 7, now, queue)
    tx.set.assert_called_once()
    queue.assert_called_once()
    assert ledger['allowance_billed_seconds'] == 7 and ledger['usage_steps'] == [0.0, 7]
    if bundle and JOB in jobs:
        assert closed.run(lambda tx: available(tx, UID, A, [A]))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'mode,pinned', [('true', False), ('drain', False), ('true', True), ('drain', True), (None, False)]
)
async def test_standard_intake_checks_mixed_bundle_before_go(vad_intake, tmp_path, monkeypatch, mode, pinned):
    db, _, _, _ = vad_intake
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-only')
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'true')
    args = upload_arguments()
    uid = args['uid']
    paths = [
        tmp_path / 'unrelated.bin',
        tmp_path / ('audio_omimobilebatch' + 'a' * 32 + '_opus_16000_1_fs160_1760000000.bin'),
    ]
    for path in paths:
        path.write_bytes(b'synthetic')
    files = [str(path) for path in paths]
    content, (_, key) = compute_sync_content_ids(uid, files)
    if pinned:

        async def move_to_go(*args):
            # The other request wins after our initial content lookup, before pin resolution.
            assert db.run(lambda tx: reserve(tx, uid, CID, SID, key, [key]))
            monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', mode)
            return pins.EnginePin('go', 2)

        monkeypatch.setattr(go_session_intake, 'admission_pin', move_to_go)
    else:
        assert db.run(lambda tx: reserve(tx, uid, CID, SID, key, [key]))
        args['routing_pin'] = pins.EnginePin()
    if mode:
        if not pinned:
            monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', mode)
        monkeypatch.setattr(
            go_session_intake, 'enroll_external_owner', lambda *a, **kw: pytest.fail('attempted handoff')
        )
        monkeypatch.setattr(intake, 'admit_session_upload', lambda *a, **kw: pytest.fail('attempted Go submission'))
    else:
        monkeypatch.delenv('MOBILE_LATE_UPLOAD_ENABLED')
        monkeypatch.setattr('database.mobile_late_identity.standard_files', lambda *_: pytest.fail('flag off'))
    monkeypatch.setattr(intake, 'decode_for_intake', lambda *a, **kw: one_unit(60))
    response = await intake.accept_upload(**dict(args, paths=files, content_id=content))
    assert response is not None and response.status_code == (503 if mode else 202)
    assert sum(table == 'jobs' for table, _ in db.rows) == int(not mode)


def test_drain_refuses_new_claims_and_keeps_existing_bindings(closed, monkeypatch):
    assert closed.run(lambda tx: reserve(tx, UID, CID, SID, AB, (A, B)))
    before = deepcopy(closed.client.rows)
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'drain')
    assert mobile_late_upload.guard_active() and not mobile_late_upload.enabled()
    assert not late.prepare(closed, **dict(REQ, content_id=C))
    assert not closed.run(lambda tx: reserve(tx, UID, CID, SID, C, (C,)))
    assert not closed.run(lambda tx: available(tx, UID, BC, (B, C)))
    _, binding = proposal()
    with pytest.raises(MobileWalConflict):
        closed.run(lambda tx: reserve_standard(tx, replace(binding, owner_id=UID, content_id=BC), (B, C)))
    assert closed.client.rows == before


@pytest.mark.parametrize('order', ['late', 'late_drain', 'go'])
def test_race_at_go_handoff_after_clean_precheck(closed, monkeypatch, order):
    from database.mobile_late_identity import require_unclaimed

    monkeypatch.setattr(pins, '_require_session_route', lambda uid: None)
    monkeypatch.setattr(go_session, 'require_ready_transport', lambda uid: None)
    monkeypatch.setattr(pins, 'require_go_cohort', lambda uid, user: None)
    monkeypatch.setattr(pins, 'step0_session_cohort_contains', lambda uid: False)
    # Model only the shallow merge of the owner engine fields missing in StrictFirestore.
    original = StrictFirestoreTransaction.set

    def set_fields(tx, ref, data, *, merge=False):
        if merge and ref.path[0] == 'batch_pipeline_dev_owners':
            return original(tx, ref, {**closed.client.rows.get(ref.path, {}), **data})
        return original(tx, ref, data, merge=merge)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', set_fields)
    closed.run(lambda tx: require_unclaimed(tx, UID, AB, (A, B)))
    if order == 'go':
        pin = pins.begin_go_handoff(closed, UID, content_id=AB, mobile_wal_ids=(A, B))
        assert pin.admits_go
        before = deepcopy(closed.client.rows)
        assert late.prepare(closed, **REQ) is None
    else:
        assert late.prepare(closed, **REQ)
        if order == 'late_drain':
            monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'drain')
        before = deepcopy(closed.client.rows)
        with pytest.raises(MobileWalConflict):
            pins.begin_go_handoff(closed, UID, content_id=AB, mobile_wal_ids=(A, B))
        assert not closed.client.transactions[-1].has_written
    assert closed.client.rows == before


@pytest.mark.asyncio
async def test_first_go_enrollment_receives_each_exact_mobile_id(vad_intake, tmp_path, monkeypatch):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-only')
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'true')
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'external_record_enabled', lambda *a: True)
    handoff = Mock(side_effect=MobileWalConflict())
    monkeypatch.setattr(go_session_intake, 'begin_go_handoff', handoff)
    monkeypatch.setattr(intake, 'admit_session_upload', lambda *a, **kw: pytest.fail('submitted conflicted file'))
    args = upload_arguments()
    paths = []
    for key in 'ab':
        path = tmp_path / ('audio_omimobilebatch' + key * 32 + '_opus_16000_1_fs160_1760000000.bin')
        path.write_bytes(b'synthetic')
        paths.append(str(path))
    content, files = compute_sync_content_ids(args['uid'], paths)
    args.update(paths=paths, content_id=content, routing_pin=pins.EnginePin())
    response = await intake.accept_upload(**args)
    assert response is not None and response.status_code == 503
    handoff.assert_called_once_with(vad_intake[0], args['uid'], content_id=content, mobile_wal_ids=tuple(files))
    assert not any(table == 'jobs' for table, _ in vad_intake[0].rows)


@pytest.mark.parametrize('mode', ['true', 'drain'])
def test_standard_bundle_replay_still_reaches_original_receipt(ledger, monkeypatch, mode):
    from database.mobile_late_identity import require_unclaimed

    _, binding = proposal()
    binding = replace(binding, owner_id=UID, content_id=AB)

    def first(tx):
        reserve_standard(tx, binding, (A, B))
        tx.put('content', f'{UID}/{AB}', {'job_id': binding.job_id})

    ledger.run(first)
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', mode)
    ledger.run(lambda tx: require_unclaimed(tx, UID, AB, (A, B)))
    with pytest.raises(MobileWalConflict):
        ledger.run(lambda tx: require_unclaimed(tx, UID, BC, (B, C)))
    with pytest.raises(MobileWalConflict):
        ledger.run(lambda tx: require_unclaimed(tx, UID, B, (B,)))


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['true', 'drain'])
@pytest.mark.parametrize('claimed', [False, True])
@pytest.mark.parametrize('engine', ['python', 'go'])
async def test_expired_go_upload_is_admitted_again_unless_a_late_recording_owns_a_file(
    vad_intake, tmp_path, monkeypatch, mode, claimed, engine
):
    """The re-admitted file passes the same phone file check as a new one, in both engines."""
    db, _, _, _ = vad_intake
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-only')
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')
    args = upload_arguments()
    uid = args['uid']
    paths = []
    for letter in 'ab':
        path = tmp_path / ('audio_omimobilebatch' + letter * 32 + '_opus_16000_1_fs160_1760000000.bin')
        path.write_bytes(b'synthetic' + letter.encode())
        paths.append(str(path))
    content, files = compute_sync_content_ids(uid, paths)
    pin = pins.EnginePin(engine, 5)
    handle = 'bp_go_' + 'b' * 64
    ledger_key = 'content', f'{uid}/{content}'
    db.rows['owners', owner_key(uid)] = {'batch_engine': engine, 'batch_engine_epoch': 5}
    receipt = {'engine': 'go', 'status': 'go_session_receipt', 'job_id': handle, 'engine_epoch': 2}
    db.rows[ledger_key] = dict(receipt)
    status = dict(job_id=handle, status='failed', total_files=1, total_segments=1, poll_after_ms=0, lane='backfill')
    status |= {'reason_code': 'allowance_expired', 'reopenable': True}
    monkeypatch.setattr(go_session, 'status', Mock(return_value=status))
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    submitted = Mock(side_effect=RuntimeError('reached Go'))
    monkeypatch.setattr(intake, 'admit_session_upload', submitted)
    monkeypatch.setattr(intake, 'decode_for_intake', lambda *a, **kw: one_unit(60))
    if claimed:
        assert db.run(lambda tx: reserve(tx, uid, CID, SID, files[1], [files[1]]))
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', mode)
    args.update(paths=paths, content_id=content, routing_pin=pin)
    response = await intake.accept_upload(**args)
    assert response is not None
    jobs = [row for (table, _), row in db.rows.items() if table == 'jobs']
    if claimed:
        assert response.status_code == 503 and not jobs
        assert db.rows[ledger_key] == receipt
        submitted.assert_not_called()
    elif engine == 'go':
        submitted.assert_called_once()
        assert not jobs
    else:
        assert response.status_code == 202 and len(jobs) == 1
        assert db.rows[ledger_key].get('engine') != 'go'
        # Its files are now taken: no late recording can claim one, and a repeat gets the same job.
        assert not db.run(lambda tx: available(tx, uid, files[1], [files[1]]))
        again = await intake.accept_upload(**args)
        assert again is not None and again.body == response.body
        assert sum(table == 'jobs' for table, _ in db.rows) == 1
