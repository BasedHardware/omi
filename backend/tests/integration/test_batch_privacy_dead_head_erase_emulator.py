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

from config.sync_owner_cancel import OPERATOR_STOP_TOKEN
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

    def unit(self, name, job_state, reason=None, retained=False):
        """A batch_live_v1 audio receipt, its in-flight object and its job (none for ``job_state=None``).

        ``retained`` stamps the receipt's retention deadline, as a commit does (stage_completion_expiry).
        """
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
                **({'cleanup_after': self.pending + timedelta(days=1)} if retained else {}),
            }
        )
        job = self.client.collection(f'{NAMESPACE}_jobs').document(segment)
        fields = {'owner_id': self.uid, 'owner_key': self.key, 'state': job_state, 'audio_uri': uri}
        if reason:
            fields['privacy_blocked_reason'] = reason
        if job_state is not None:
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


def test_erases_fenced_and_orphaned_audio_and_keeps_only_retained_transcribed_audio(plane, monkeypatch):
    erased = [
        plane.unit('a-retired', 'privacy_blocked', RETIRED),
        # Lease recovery (quarantine_fenced) fences a unit without naming the reason.
        plane.unit('b-fenced', 'privacy_blocked'),
        plane.unit('c-deleted', 'privacy_blocked', 'conversation_deleted'),
        # An upload never admitted: nothing else owns its cleanup.
        plane.unit('d-orphan', None),
    ]
    kept = [
        # A transcribed capture span; retention owns the object from the commit.
        plane.unit('e-capture-span', 'committed', retained=True),
        plane.unit('f-expired-job', None, retained=True),
    ]
    intent, clock = _opt_out(plane, monkeypatch)
    for _, _, blob in erased + kept:
        blob.upload_from_string(b'in-flight audio')
    snapshots = [(job.get().to_dict() if job.get().exists else None) for _, job, _ in kept]
    before = _skipped('finished')

    _drain(plane, clock)

    assert not intent.reference.get().exists
    for ref, job, blob in erased:
        assert not ref.get().exists and not blob.exists()
        if job.get().exists:
            assert job.get().get('audio_erased_at') is not None
    for (ref, job, blob), snapshot in zip(kept, snapshots):
        assert ref.get().exists and blob.exists()
        assert (job.get().to_dict() if job.get().exists else None) == snapshot
    assert _skipped('finished') == before + 2


def _retry_row(plane, receipt):
    rows = [row for row in plane.client.collection(intents.COLLECTION).stream() if row.get('artifact_id') == receipt.id]
    return rows[0] if rows else None


@pytest.mark.parametrize('state', ['quarantined', 'quarantine_parked', 'dead', 'committed'])
def test_parked_job_keeps_a_receipt_obligation_without_blocking_the_owner(plane, monkeypatch, state):
    # Committed without a retention deadline: nothing owns cleanup yet, so the obligation stays.
    parked, job, parked_blob = plane.unit('a-parked', state)
    later, _, later_blob = plane.unit('b-fenced', 'privacy_blocked')
    intent, clock = _opt_out(plane, monkeypatch)
    parked_blob.upload_from_string(b'in-flight audio')
    later_blob.upload_from_string(b'in-flight audio')

    for _ in range(20):
        sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.client)
        if not intent.reference.get().exists:
            break
        clock[0] += sweeps.PAGE_RETRY

    # The receipt after the parked one is erased; the owner's scan completes.
    assert not intent.reference.get().exists and not later.get().exists and not later_blob.exists()
    # The parked receipt keeps its own retry intent, off the due queue, nothing erased.
    retry = _retry_row(plane, parked)
    assert retry is not None and retry.get('execute_at') > clock[0]
    assert parked.get().exists and parked_blob.exists()

    # Recovery requeues the unit and the fence refuses it: the retry erases it.
    job.update({'state': 'privacy_blocked'})
    clock[0] += sweeps.RETRY
    for _ in range(5):
        sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.client)
        clock[0] += sweeps.PAGE_RETRY
    assert _retry_row(plane, parked) is None and not parked.get().exists and not parked_blob.exists()


@pytest.mark.parametrize('policy', [sweeps.DEAD_HEADS, 'recording_policy'])
def test_only_the_exact_mark_of_an_operator_keeps_a_stopped_row(plane, monkeypatch, policy):
    """Its owner asked to delete the upload, and the next request of the phone erases the row and gets the answer."""
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', f'account_deleted,{policy}')
    stopped, job, blob = plane.unit('a-stopped', 'privacy_blocked')
    job.update({'token': OPERATOR_STOP_TOKEN})
    others = [plane.unit(f'b-{index}', 'privacy_blocked') for index in range(3)]
    for (_, other, _), token in zip(others, ('', f'{OPERATOR_STOP_TOKEN}-2', 'kept-for-one-file')):
        other.update({'token': token})
    intent, clock = _opt_out(plane, monkeypatch)
    for item in (blob, *(other[2] for other in others)):
        item.upload_from_string(b'in-flight audio')
    before = job.get().to_dict()

    for _ in range(20):
        sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.client)
        clock[0] += sweeps.PAGE_RETRY

    assert not intent.reference.get().exists
    assert not any(receipt.get().exists or audio.exists() for receipt, _, audio in others)
    assert stopped.get().exists and blob.exists() and job.get().to_dict() == before
    assert _retry_row(plane, stopped) is not None  # not forgotten either


@pytest.mark.parametrize('token, state', [(OPERATOR_STOP_TOKEN, 'privacy_blocked'), ('', 'quarantined')])
def test_the_sweep_of_a_deleted_account_erases_every_row(plane, monkeypatch, token, state):
    receipt, job, blob = plane.unit('a-stopped', state)
    job.update({'token': token})
    blob.upload_from_string(b'in-flight audio')
    plane.client.collection('users').document(plane.uid).delete()
    plane.client.collection('account_deletions').document(plane.uid).set({'wipe_status': 'completed'})
    [intent] = plane.client.collection(intents.COLLECTION).stream()
    assert intent.get('reason') == 'account_deleted'
    clock = [plane.pending + timedelta(seconds=10)]
    monkeypatch.setattr(sweeps, '_now', lambda: clock[0])
    _drain(plane, clock)
    assert not receipt.get().exists and not blob.exists()


def test_a_full_pass_of_the_recording_setting_waits_for_no_parked_job(plane, monkeypatch):
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', 'account_deleted,recording_policy')
    receipt, _, blob = plane.unit('a-parked', 'quarantined')
    intent, clock = _opt_out(plane, monkeypatch)
    blob.upload_from_string(b'in-flight audio')
    _drain(plane, clock)
    assert not intent.reference.get().exists and not receipt.get().exists and not blob.exists()


def test_a_job_that_never_settles_dead_letters_visibly(plane, monkeypatch):
    parked, _, blob = plane.unit('a-parked', 'quarantined')
    intent, clock = _opt_out(plane, monkeypatch)
    blob.upload_from_string(b'in-flight audio')
    for _ in range(40):
        sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.client)
        clock[0] += sweeps.RETRY

    retry = _retry_row(plane, parked)
    assert not intent.reference.get().exists
    assert retry is not None and retry.get('dead_letter_error') == 'recording_job_parked'
    assert 'execute_at' not in retry.to_dict() and parked.get().exists and blob.exists()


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
    head.update({'cleanup_after': clock[0] + timedelta(days=1)})  # the commit stamps retention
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
