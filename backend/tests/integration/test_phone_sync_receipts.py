"""Only synthetic attempts on a loopback Firestore emulator with the checked-in rules."""

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
from pathlib import Path
import socket
import subprocess
import time
from types import SimpleNamespace
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import httpx
from prometheus_client import generate_latest
import pytest

from database import (
    _client,
    batch_pipeline_privacy,
    batch_pipeline_purge,
    conversation_tombstones,
    conversations,
    pipeline_ledger as ledger,
    proactivity,
    user_data_deletion,
)
from database.phone_sync_receipts import Arrival, Binding, ReceiptWorker
from database.record_audio import seal_record_audio
from tests.unit.test_sync_capture_time_skew import client as sync_client, _filename, _post_sync

FLAG = 'PHONE_SYNC_FIRST_RECEIPT_ENABLED'
ORIGINAL = hmac.digest(b'synthetic-only', b'fixture-original', hashlib.sha256).hex()
PROJECT = 'demo-phone-receipts'


@pytest.fixture(scope='module')
def host():
    jars = sorted((Path.home() / '.cache/firebase/emulators').glob('cloud-firestore-emulator-*.jar'))
    if not jars:
        pytest.skip('requires local Firebase Firestore emulator jar')
    rules = Path(__file__).resolve().parents[3] / 'firestore.rules'
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        [
            'java',
            '-XX:ActiveProcessorCount=2',
            '-Xmx384m',
            '-jar',
            str(jars[-1]),
            '--host=127.0.0.1',
            f'--port={port}',
            f'--project_id={PROJECT}',
            f'--rules={rules}',
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 12
        while True:
            assert time.monotonic() < deadline and proc.poll() is None, 'local emulator unavailable'
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.04)
        yield f'127.0.0.1:{port}'
    finally:
        proc.terminate()
        try:
            proc.wait(4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(3)


@pytest.fixture
def db(host, monkeypatch):
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', host)
    monkeypatch.setenv('PIPELINE_LEDGER', 'on')
    monkeypatch.setenv(FLAG, 'on')
    client = firestore.Client(project=PROJECT, credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(conversations, 'invalidate_people_stats_cache', lambda *_: None)
    monkeypatch.setattr(conversations, '_delete_conversation_search_index', lambda *_: None)
    monkeypatch.setattr(conversations, 'stop_quiet_check_for_conversation', lambda *_, **__: None)
    monkeypatch.setattr(conversations, 'leave_capture_group', lambda *_, **__: None)
    monkeypatch.setattr(conversations.speaker_auto_enroll, 'retract_conversation', lambda *_, **__: None)
    monkeypatch.setattr(proactivity, 'purge_source_items', lambda **_: None)
    try:
        yield client
    finally:
        client.close()


def seed(db, *, failed=False, uid=None):
    uid = uid or 'private-owner-' + uuid4().hex
    cid = 'private-recording-' + uuid4().hex
    root = db.collection('users').document(uid)
    root.set({'private_cloud_sync_enabled': True, 'data_protection_level': 'standard'})
    source = root.collection('conversations').document(cid)
    source.set(
        {
            'id': cid,
            'status': 'completed',
            'private_cloud_sync_enabled': True,
            'record_lane_owner': 'batch_live_v1',
            'record_upload_failed': failed,
        }
    )
    assert seal_record_audio(uid, cid, firestore_client=db) == ('upload_failed' if failed else None)
    ref = ledger.ledger_ref(db, uid, cid)
    binding = Binding(uid, cid, 0, source.get().create_time, ref.get().create_time)
    return binding, ref, Arrival(1, ledger.phone_receipt_now_us(), (0, 1))


@pytest.mark.parametrize('failed', [False, True])
def test_delete_and_retry(db, monkeypatch, failed):
    b, ref, first = seed(db, failed=failed)
    w = ReceiptWorker(db)
    assert w.observe(b, ORIGINAL, first)
    assert w.history(b, ORIGINAL, closed_count=1) == (first,)
    other, other_ref, arrival = seed(db, uid=b.uid)
    assert w.observe(other, ORIGINAL, arrival)
    monkeypatch.setenv(FLAG, 'off')
    conversations.delete_conversation(b.uid, b.recording)
    assert not ref.get().exists
    assert ledger.PHONE_RECEIPTS in other_ref.get().to_dict()
    monkeypatch.setenv(FLAG, 'on')
    for event in [first, replace(first, ordinal=2, received_us=ledger.phone_receipt_now_us())]:
        assert not ReceiptWorker(db).observe(b, ORIGINAL, event)
    assert not ref.get().exists
    # ID reuse cannot authorize a queued observation for a different generation.
    source = db.collection('users').document(b.uid).collection('conversations').document(b.recording)
    source.set({'private_cloud_sync_enabled': True})
    assert ledger.advance(b.uid, b.recording, ledger.SEALED, firestore_client=db)
    assert not ReceiptWorker(db).observe(b, ORIGINAL, first)
    assert ledger.PHONE_RECEIPTS not in ref.get().to_dict()


def test_unbound_attempt_cannot_be_erased_by_recording_key(db):
    b, ref, first = seed(db)
    # Counterexample to the earlier sibling-key design. No recording key is known at failure.
    orphan = ref.parent.document('ps1_s_' + ORIGINAL)
    orphan.set({'arrived': first.received_us})
    conversations.delete_conversation(b.uid, b.recording)
    assert not ref.get().exists
    assert orphan.get().exists
    orphan.delete()
    w = ReceiptWorker(db)
    assert not w.observe(None, ORIGINAL, first)
    assert not w.enabled()
    assert not list(ref.parent.limit(1).stream())


@pytest.mark.parametrize('root_missing', [False, True])
def test_account_erasure_and_late_worker(db, monkeypatch, root_missing):
    b, ref, first = seed(db, failed=True)
    assert ReceiptWorker(db).observe(b, ORIGINAL, first)
    # Include a synthetic orphan from the rejected design. The recursive account wipe reaches it.
    orphan = ref.parent.document('ps1_s_' + ORIGINAL)
    orphan.set({'arrived': first.received_us})
    marker = db.collection('account_deletions').document(b.uid)
    marker.set({'wipe_status': 'running'})
    assert not ReceiptWorker(db).observe(b, ORIGINAL, replace(first, ordinal=2))
    assert ReceiptWorker(db).history(b, ORIGINAL, closed_count=1) is None
    if root_missing:
        db.collection('users').document(b.uid).delete()
    monkeypatch.setenv(FLAG, 'off')
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *_: None)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_: None)
    monkeypatch.setattr(user_data_deletion, 'search_apps_db', lambda *_, **__: [])
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda *_a, **_kw: None)
    monkeypatch.setattr(user_data_deletion, 'generation_ref', lambda _ref: SimpleNamespace(delete=lambda: None))
    result = user_data_deletion.purge_user_subtree(b.uid, db, _client.delete_collection_recursive)
    assert result['status'] == 'ok'
    assert not ref.get().exists and not orphan.get().exists
    marker.set({'wipe_status': 'completed'})
    monkeypatch.setenv(FLAG, 'on')
    assert not ReceiptWorker(db).observe(b, ORIGINAL, first)
    assert not ref.get().exists


@pytest.mark.parametrize('failure', ['marker', 'tombstone', 'missing_source', 'soft_delete', 'generation', 'opt_out'])
def test_late_worker_checks_current_authority(db, failure):
    b, ref, a = seed(db)
    owner = db.collection('users').document(b.uid)
    source = owner.collection('conversations').document(b.recording)
    if failure == 'marker':
        db.collection('account_deletions').document(b.uid).set({'wipe_status': 'invalid'})
    elif failure == 'tombstone':
        owner.collection('deleted_conversations').document(b.recording).set({'deleted': True})
    elif failure == 'missing_source':
        source.delete()
    elif failure == 'soft_delete':
        source.update({'deleted': True})
    elif failure == 'generation':
        db.collection(batch_pipeline_privacy.PRIVACY_COLLECTION).document(
            batch_pipeline_privacy.privacy_owner_key(b.uid)
        ).set({'generation': 1, 'blocked': False, 'purging': False})
    else:
        owner.update({'private_cloud_sync_enabled': False})
    worker = ReceiptWorker(db)
    assert not worker.observe(b, ORIGINAL, a)
    assert not worker.enabled()
    assert ledger.PHONE_RECEIPTS not in ref.get().to_dict()


@pytest.mark.parametrize('setting', [None, 'off', 'invalid'])
def test_disabled_without_io(monkeypatch, setting):
    if setting is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, setting)
    w = ReceiptWorker(None)
    assert not w.enabled()
    assert not w.observe(None, ORIGINAL, Arrival(1, 1))
    assert w.history(None, ORIGINAL, closed_count=1) is None


@pytest.mark.parametrize('project,host', [('prod', '127.0.0.1:8080'), (PROJECT, None), (PROJECT, 'remote:1234')])
def test_switch_cannot_enable_live_measurement(monkeypatch, project, host):
    monkeypatch.setenv(FLAG, 'on')
    w = ReceiptWorker(SimpleNamespace(project=project, _emulator_host=host))
    assert not w.enabled()


@pytest.mark.parametrize('rewrite', ['stage', 'end'])
def test_expiry_before_ttl_cleanup_and_no_renewal(db, monkeypatch, rewrite):
    b, ref, first = seed(db)
    w = ReceiptWorker(db)
    assert w.observe(b, ORIGINAL, first)
    initial = ref.get().to_dict()
    birth = round(b.source_created.timestamp() * 1_000_000)
    expiry = birth + 26 * 3600 * 1_000_000
    assert initial[ledger.PHONE_RECEIPTS]['born_us'] == birth
    assert initial['expires_at'].timestamp() * 1_000_000 > expiry
    now = [expiry - 1]
    monkeypatch.setattr(ledger, 'phone_receipt_now_us', lambda: now[0])
    # Refresh the enclosing stage deadline near expiry. The measurement clock must not move.
    assert ledger.advance(b.uid, b.recording, ledger.TRANSCRIBED, firestore_client=db, now=now[0] / 1e6)
    second = Arrival(2, now[0])
    assert w.observe(b, ORIGINAL, second)
    assert w.history(b, ORIGINAL, closed_count=2) == (first, second)
    before = ref.get()
    assert before.to_dict()[ledger.PHONE_RECEIPTS]['born_us'] == birth
    now[0] += 1
    assert w.history(b, ORIGINAL, closed_count=2) is None
    assert not w.observe(b, ORIGINAL, first)
    assert not w.observe(b, ORIGINAL, Arrival(3, now[0]))
    assert ref.get().update_time == before.update_time  # No TTL sweep was needed.
    monkeypatch.setenv(FLAG, 'off')
    if rewrite == 'stage':
        assert ledger.advance(b.uid, b.recording, ledger.NOTED, firestore_client=db)
    else:
        assert ledger.record_end(b.uid, b.recording, end_type='user_initiated', end_at=123, firestore_client=db)
    assert ledger.PHONE_RECEIPTS not in ref.get().to_dict()
    monkeypatch.setenv(FLAG, 'on')
    assert not ReceiptWorker(db).observe(b, ORIGINAL, Arrival(3, now[0]))
    assert ledger.PHONE_RECEIPTS not in ref.get().to_dict()


def test_reversed_arrivals_missing_send_and_conflicting_ordinal(db):
    b, ref, first = seed(db)
    w = ReceiptWorker(db)
    second = Arrival(2, ledger.phone_receipt_now_us())
    assert w.observe(b, ORIGINAL, second)
    assert w.history(b, ORIGINAL, closed_count=2) is None
    assert w.observe(b, ORIGINAL, first)
    assert w.history(b, ORIGINAL, closed_count=2) == (first, second)
    assert w.history(b, ORIGINAL, closed_count=1) is None
    assert w.history(b, ORIGINAL, closed_count=3) is None
    assert w.history(b, 'd' * 64, closed_count=2) is None
    before = ref.get()
    assert w.observe(b, ORIGINAL, first)
    assert ref.get().update_time == before.update_time
    assert not w.observe(b, ORIGINAL, replace(first, holes=()))
    assert not w.enabled()
    assert w.history(b, ORIGINAL, closed_count=2) is None
    assert not w.observe(b, ORIGINAL, Arrival(3, ledger.phone_receipt_now_us()))
    assert ref.get().to_dict()[ledger.PHONE_RECEIPTS]['invalid']
    assert ReceiptWorker(db).history(b, ORIGINAL, closed_count=2) is None
    assert not ReceiptWorker(db).observe(b, ORIGINAL, first)


@pytest.mark.parametrize(
    'bad',
    [
        dict(ordinal=17),
        dict(ordinal=True),
        dict(holes=(5, 4)),
        dict(holes=(2,)),
        dict(holes=tuple(range(66))),
        dict(received_us=0),
    ],
)
def test_bad_input_stops_collection(db, bad):
    b, ref, a = seed(db)
    w = ReceiptWorker(db)
    assert not w.observe(b, ORIGINAL, replace(a, **bad))
    assert not w.enabled()
    assert ledger.PHONE_RECEIPTS not in ref.get().to_dict()


def test_no_client_access_or_census_exposure(db, host):
    b, ref, a = seed(db)
    assert ReceiptWorker(db).observe(b, ORIGINAL, a)
    # Admin fixture sees it. The same loopback database enforces the repository's client rules.
    assert ledger.PHONE_RECEIPTS in ref.get().to_dict()
    url = f'http://{host}/v1/projects/{PROJECT}/databases/(default)/documents/{ref.path}'
    with httpx.Client(trust_env=False, timeout=5) as http:
        assert http.get(url).status_code == 403
        assert http.patch(url, json={'fields': {}}).status_code == 403
        assert http.delete(url).status_code == 403
    now = time.time()
    rows = list(ledger.iter_window(now - 60, now + 60, uid=b.uid, firestore_client=db))
    assert len(rows) == 1 and ledger.PHONE_RECEIPTS not in rows[0]
    fleet = list(ledger.iter_global_window(now - 60, now + 60, firestore_client=db))
    assert any(owner == b.uid for owner, _ in fleet)
    assert all(ledger.PHONE_RECEIPTS not in row for _, row in fleet)
    assert ORIGINAL not in repr(rows + fleet)


def test_failure_disables_worker_without_leaking_content_or_blocking_erasure(db, monkeypatch, caplog):
    b, ref, a = seed(db)
    w = ReceiptWorker(db)
    assert w.observe(b, ORIGINAL, a)
    private = (b.uid, b.recording, ORIGINAL, 'synthetic-audio-token', 'synthetic-text-token')

    def unavailable(*args, **kwargs):
        raise RuntimeError(' '.join(private))

    caplog.clear()
    with monkeypatch.context() as mp:
        mp.setattr(db, 'transaction', unavailable)
        assert not w.observe(b, ORIGINAL, replace(a, ordinal=2))
    assert not w.enabled()
    assert not w.observe(b, ORIGINAL, replace(a, ordinal=2))
    exported = generate_latest().decode()
    assert 'omi_fallback_total' in exported and 'phone_receipt' in exported
    assert all(value not in exported + caplog.text for value in private)
    conversations.delete_conversation(b.uid, b.recording)
    assert not ref.get().exists


def test_upload_survives_measurement_failure(db, sync_client, monkeypatch):
    b, _, a = seed(db)
    w = ReceiptWorker(db)
    with monkeypatch.context() as mp:

        def fail(*_, **__):
            raise RuntimeError('synthetic store outage')

        mp.setattr(db, 'transaction', fail)
        assert not w.observe(b, ORIGINAL, a)
    assert not w.enabled()
    response = _post_sync(sync_client, _filename(-30))
    assert response.status_code == 202
    assert response.json()['status'] == 'completed'


def test_concurrent_write_and_delete_leave_no_private_row(db):
    b, ref, a = seed(db)
    assert ReceiptWorker(db).observe(b, ORIGINAL, a)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(ReceiptWorker(db).observe, b, ORIGINAL, replace(a, ordinal=2))
        conversations.delete_conversation(b.uid, b.recording)
        pending.result(timeout=8)
    assert not ref.get().exists
    assert not ReceiptWorker(db).observe(b, ORIGINAL, a)


def test_incomplete_delete_refuses_late_write_and_retries_erasure_while_off(db, monkeypatch):
    b, ref, a = seed(db, failed=True)
    w = ReceiptWorker(db)
    assert w.observe(b, ORIGINAL, a)

    monkeypatch.setattr(conversation_tombstones, 'db', db)
    with conversation_tombstones.defer_batch_purges(b.uid):
        conversation_tombstones.record_deletion(b.uid, b.recording, expected_exists=True)
    source = db.collection('users').document(b.uid).collection('conversations').document(b.recording)
    original_delete = firestore.Transaction.delete

    def fail(tx, target, *args, **kwargs):
        if target.path == ref.path:
            raise RuntimeError('injected cleanup failure')
        return original_delete(tx, target, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(firestore.Transaction, 'delete', fail)
        with pytest.raises(RuntimeError, match='injected cleanup failure'):
            conversations.delete_conversation(b.uid, b.recording)
    assert source.get().exists and ref.get().exists
    assert not w.observe(b, ORIGINAL, replace(a, ordinal=2))
    assert not w.enabled()
    assert ReceiptWorker(db).history(b, ORIGINAL, closed_count=1) is None
    monkeypatch.setenv(FLAG, 'off')
    conversations.delete_conversation(b.uid, b.recording)
    assert not source.get().exists and not ref.get().exists


def test_empty_ledger_is_never_created(db):
    b, ref, a = seed(db)
    ref.delete()
    w = ReceiptWorker(db)
    assert not w.observe(b, ORIGINAL, a)
    assert not w.enabled()
    assert not ref.get().exists


def test_no_new_document_or_partial_overflow(db):
    b, ref, first = seed(db)
    w = ReceiptWorker(db)
    for i in range(20):
        assert w.observe(b, f'{i:064x}', first)
    before = ref.get()
    assert not w.observe(b, ORIGINAL, first)
    assert not w.enabled()
    assert ref.get().update_time == before.update_time
    assert [row.id for row in ref.parent.limit(2).stream()] == [b.recording]


def test_generation_change_hides_old_receipts_even_with_a_new_binding(db):
    b, ref, first = seed(db)
    assert ReceiptWorker(db).observe(b, ORIGINAL, first)
    db.collection(batch_pipeline_privacy.PRIVACY_COLLECTION).document(
        batch_pipeline_privacy.privacy_owner_key(b.uid)
    ).set({'generation': 1, 'blocked': False, 'purging': False})
    w = ReceiptWorker(db)
    assert w.history(replace(b, generation=1), ORIGINAL, closed_count=1) is None
    assert not w.enabled()
