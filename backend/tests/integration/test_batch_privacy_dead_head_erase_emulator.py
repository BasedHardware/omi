"""Dead-heads-only recording_policy execution (SCA-6348, David's SCA-9622 2026-12-17 decision).

The fleet restriction keeps recording_policy out of execution. With its dead-heads token an intent erases
the receipts of heads the scheduler retired as recording_privacy_changed, waits on live jobs, and
never touches capture spans the owner's setting allows us to transcribe.
Run: firebase emulators:exec --only firestore --project demo-omi \
  "cd backend && FIRESTORE_EMULATOR_HOST=127.0.0.1:8080 .venv/bin/python -m pytest \
  tests/integration/test_batch_privacy_dead_head_erase_emulator.py"
"""

from datetime import datetime, timedelta, timezone
import hashlib
import os
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import batch_privacy_late_intents as intents, batch_privacy_late_sweeps as sweeps
from prometheus_client import REGISTRY
from utils.other.local_storage import LocalStorageClient

pytestmark = pytest.mark.integration

NAMESPACE = 'batch_pipeline_prod'
BUCKET = 'synthetic-late-batch'
RETIRED = 'recording_privacy_changed'


class Plane:
    def __init__(self, client, uid, storage):
        self.client, self.uid, self.storage = client, uid, storage
        self.key = hashlib.sha256(uid.encode()).hexdigest()
        self.pending = datetime.now(timezone.utc) + timedelta(minutes=30)

    def unit(self, name, job_state, reason=None):
        """A batch_live_v1 audio receipt, its in-flight object and its job."""
        segment = f'synthetic-{name}'
        path = f'batch-pipeline/{NAMESPACE}/owners/{self.key}/audio/{segment}/{uuid4().hex}.enc'
        uri = f'gs://{BUCKET}/{path}'
        receipt = self.client.collection(f'{NAMESPACE}_artifacts').document(name)
        receipt.set(
            {
                'owner_key': self.key,
                'owner_id': self.uid,
                'segment_id': segment,
                'conversation_ids': ['synthetic-recording'],
                'kind': 'audio',
                'record_origin': True,
                'record_lane_owner': 'batch_live_v1',
                'uri': uri,
                'write_pending_until': self.pending,
            }
        )
        job = self.client.collection(f'{NAMESPACE}_jobs').document(segment)
        fields = {'owner_id': self.uid, 'owner_key': self.key, 'state': job_state, 'audio_uri': uri}
        if reason:
            fields['privacy_blocked_reason'] = reason
        job.set(fields)
        return receipt, job, self.storage.bucket(BUCKET).blob(path)


@pytest.fixture
def plane(monkeypatch, tmp_path):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    from database import _client

    client = firestore.Client(project=f'demo-dead-head-{uuid4().hex[:10]}', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    storage = LocalStorageClient(tmp_path / 'late-purge')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', BUCKET)
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', f'account_deleted,{sweeps.DEAD_HEADS}')
    monkeypatch.setattr(sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(sweeps, 'purge_owner', lambda namespace, owner: 0)
    uid = f'synthetic-dead-head-{uuid4().hex[:10]}'
    client.collection('users').document(uid).set({'private_cloud_sync_enabled': True})
    return Plane(client, uid, storage)


def _opt_out(plane, monkeypatch):
    """Turn cloud sync off, land the in-flight objects and move the clock past the upload window."""
    plane.client.collection('users').document(plane.uid).update({'private_cloud_sync_enabled': False})
    [intent] = plane.client.collection(intents.COLLECTION).stream()
    assert intent.get('reason') == 'recording_policy' and intent.get('scope_verified') is True
    clock = [plane.pending + timedelta(seconds=10)]
    monkeypatch.setattr(sweeps, '_now', lambda: clock[0])
    return intent, clock


def _drain(plane, clock, ticks=20):
    seen = []
    for _ in range(ticks):
        seen.append(sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.client))
        if not plane.client.collection(intents.COLLECTION).document(_only_intent(plane)).get().exists:
            break
        clock[0] += sweeps.PAGE_RETRY
    return seen


def _skipped(sink):
    labels = {'reason': 'recording_policy', 'sink': f'skipped_{sink}'}
    return REGISTRY.get_sample_value('omi_batch_pipeline_privacy_post_window_operations_total', labels) or 0.0


def _only_intent(plane):
    ids = [row.id for row in plane.client.collection(intents.COLLECTION).stream()]
    return ids[0] if ids else 'none'


def test_erases_only_the_dead_head_and_keeps_finished_and_unadmitted_audio(plane, monkeypatch):
    dead, dead_job, dead_blob = plane.unit('a-dead', 'privacy_blocked', RETIRED)
    # Lease recovery (quarantine_fenced) fences a unit without naming the reason.
    fenced, fenced_job, fenced_blob = plane.unit('b-fenced', 'privacy_blocked')
    span, span_job, span_blob = plane.unit('c-capture-span', 'committed')
    other, other_job, other_blob = plane.unit('d-deleted', 'privacy_blocked', 'conversation_deleted')
    failed, failed_job, failed_blob = plane.unit('e-quarantined', 'quarantined')
    intent, clock = _opt_out(plane, monkeypatch)
    for blob in (dead_blob, fenced_blob, span_blob, other_blob, failed_blob):
        blob.upload_from_string(b'in-flight audio')
    kept = {
        ref.id: (ref, job, blob, job.get().to_dict())
        for ref, job, blob in (
            (span, span_job, span_blob),
            (other, other_job, other_blob),
            (failed, failed_job, failed_blob),
        )
    }
    before = {sink: _skipped(sink) for sink in ('finished', 'other_reason', 'terminal')}

    _drain(plane, clock)

    assert not intent.reference.get().exists
    for ref, job, blob in ((dead, dead_job, dead_blob), (fenced, fenced_job, fenced_blob)):
        assert not ref.get().exists and not blob.exists()
        assert job.get().get('audio_erased_at') is not None
    for ref, job, blob, snapshot in kept.values():
        assert ref.get().exists and blob.exists() and job.get().to_dict() == snapshot
    for sink, count in before.items():
        assert _skipped(sink) >= count + 1


def test_live_job_holds_the_intent_until_the_scheduler_retires_it(plane, monkeypatch):
    head, job, blob = plane.unit('a-head', 'ready')
    intent, clock = _opt_out(plane, monkeypatch)
    blob.upload_from_string(b'in-flight audio')

    outcomes = _drain(plane, clock, ticks=3)
    assert {'waiting_for_head': 1} in outcomes
    assert intent.reference.get().exists and blob.exists() and head.get().exists
    # Not due while it waits: the done check counts execute_at <= now only.
    assert intent.reference.get().get('execute_at') > clock[0]

    # The pull retires the head (SCA-9622 path); the next due tick erases it.
    job.update({'state': 'privacy_blocked', 'privacy_blocked_reason': RETIRED})
    clock[0] += sweeps.RETRY
    _drain(plane, clock)
    assert not intent.reference.get().exists and not blob.exists() and not head.get().exists


@pytest.mark.parametrize('state', ['leased', 'provider_pending', 'provider_running', 'vendor_held', 'result_ready'])
def test_live_job_that_finishes_is_kept_and_the_intent_completes(plane, monkeypatch, state):
    head, job, blob = plane.unit('a-span', state)
    intent, clock = _opt_out(plane, monkeypatch)
    blob.upload_from_string(b'in-flight audio')
    assert {'waiting_for_head': 1} in _drain(plane, clock, ticks=3)

    job.update({'state': 'committed'})
    clock[0] += sweeps.RETRY
    _drain(plane, clock)
    assert not intent.reference.get().exists and blob.exists() and head.get().exists


def test_failed_object_delete_retries_and_acknowledges_only_after_erasure(plane, monkeypatch):
    dead, _, blob = plane.unit('a-dead', 'privacy_blocked', RETIRED)
    intent, clock = _opt_out(plane, monkeypatch)
    blob.upload_from_string(b'in-flight audio')
    real = sweeps.delete_batch_object
    failures = [1]

    def flaky(*args, **kwargs):
        if failures[0]:
            failures[0] -= 1
            raise TimeoutError('synthetic storage outage')
        return real(*args, **kwargs)

    monkeypatch.setattr(sweeps, 'delete_batch_object', flaky)
    assert sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.client) == {'retry': 1}
    assert intent.reference.get().exists and dead.get().exists  # not acknowledged on a failed tick

    clock[0] += sweeps.RETRY
    _drain(plane, clock)
    assert not intent.reference.get().exists and not blob.exists() and not dead.get().exists


def test_re_enabling_sync_mid_run_keeps_the_obligation(plane, monkeypatch):
    dead, _, blob = plane.unit('a-dead', 'privacy_blocked', RETIRED)
    intent, clock = _opt_out(plane, monkeypatch)
    blob.upload_from_string(b'in-flight audio')
    plane.client.collection('users').document(plane.uid).update({'private_cloud_sync_enabled': True})

    _drain(plane, clock)
    assert not intent.reference.get().exists and not blob.exists() and not dead.get().exists


def test_without_the_token_recording_policy_stays_out_of_execution(plane, monkeypatch):
    dead, _, blob = plane.unit('a-dead', 'privacy_blocked', RETIRED)
    intent, clock = _opt_out(plane, monkeypatch)
    blob.upload_from_string(b'in-flight audio')
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', 'account_deleted')

    for _ in range(3):
        assert sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.client) == {}
        clock[0] += sweeps.PAGE_RETRY
    assert intent.reference.get().exists and dead.get().exists and blob.exists()
