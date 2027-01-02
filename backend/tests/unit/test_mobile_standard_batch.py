import hashlib
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock
from google.api_core.exceptions import DeadlineExceeded
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client
from starlette.datastructures import UploadFile
from tests.unit.test_sync_cloud_tasks import _load_sync_router_for_fast_path

import pytest

from database.firestore_read_scope import request_read_budget
from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.other.list_budget import ListReadBudget
from utils.audio_timeline import CaptureTimeline
from utils.other import storage
from utils.observability.sync_upload import log_ingest_failure
from routers.listen import receiver as receiver_module
from routers.listen.contracts import ListenSessionState
from routers.listen.demand_routing import LiveDemandRouting
from routers.listen.receiver import ListenReceiver


class Blob:
    def __init__(self, name):
        self.name = name
        self.data = None
        self.metadata = None

    def upload_from_string(self, data, **kwargs):
        self.data = data


class Bucket:
    def __init__(self):
        self.blobs = {}

    def blob(self, name):
        return self.blobs.setdefault(name, Blob(name))


@pytest.mark.parametrize('protection', ['standard', 'enhanced'])
def test_archive_original_opus_and_silence_before_decode(monkeypatch, tmp_path, protection):
    # WAL framing containing an unchanged speech frame and an unchanged silent frame.
    raw = b'\x03\x00\x00\x00abc\x03\x00\x00\x00\xf8\xff\xfe'
    audio = tmp_path / 'audio_omimobilebatch001_opus_16000_1_fs160_1000.bin'
    audio.write_bytes(raw)
    bucket = Bucket()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: protection)
    monkeypatch.setattr(storage.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(storage.encryption, 'encrypt_audio_chunk', lambda data, uid: b'encrypted:' + data)
    storage.archive_mobile_batch_raw_files('owner', [str(audio)])
    storage.archive_mobile_batch_raw_files('owner', [str(audio)])
    assert len(bucket.blobs) == 1
    blob = next(iter(bucket.blobs.values()))
    assert blob.data == (b'encrypted:' + raw if protection == 'enhanced' else raw)
    assert blob.metadata['sha256'] == hashlib.sha256(raw).hexdigest()
    assert blob.name.startswith('raw-mobile-batch/owner/')


def test_legacy_upload_does_not_gain_archive_io(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, '_get_storage_client', lambda: pytest.fail('legacy upload must remain unchanged'))
    storage.archive_mobile_batch_raw_files('owner', [str(tmp_path / 'audio_omi_opus_16000_1_fs160_1000.bin')])


def test_archive_failure_propagates_for_retry(monkeypatch, tmp_path):
    audio = tmp_path / 'audio_omimobilebatch001_opus_16000_1_fs160_1000.bin'
    audio.write_bytes(b'original')

    class Broken(Blob):
        def upload_from_string(self, *args, **kwargs):
            raise OSError('storage unavailable')

    monkeypatch.setattr(
        storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: SimpleNamespace(blob=Broken))
    )
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'standard')
    monkeypatch.setattr(storage.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    with pytest.raises(OSError):
        storage.archive_mobile_batch_raw_files('owner', [str(audio)])


@pytest.fixture
def mobile_sync_router():
    # Router/module loading and dependency stubs are fixture setup, not upload
    # behavior. Keep their cleanup paired here, including on assertion failure.
    module, saved, jobs, bytes_io, _, _ = _load_sync_router_for_fast_path()
    try:
        yield module, jobs, bytes_io
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for name, original in saved.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


@pytest.mark.asyncio
@pytest.mark.parametrize('archive_fails', [False, True])
async def test_upload_acceptance_requires_archive_before_receipt_or_dispatch(mobile_sync_router, archive_fails):
    module, jobs, bytes_io = mobile_sync_router
    calls = []

    def archive(uid, paths, metadata=None):
        calls.append(('archive', uid, list(paths)))
        if archive_fails:
            raise OSError('archive unavailable')

    module.archive_mobile_batch_raw_files = archive
    module.start_background_task = MagicMock()
    uploads = [UploadFile(filename='audio_omimobilebatch001_opus_16000_1_fs160_1000.bin', file=bytes_io(b'original'))]
    if archive_fails:
        with pytest.raises(module.HTTPException) as rejected:
            await module.sync_local_files_v2(files=uploads, uid='test-uid')
        assert rejected.value.status_code == 500
        response = None
    else:
        response = await module.sync_local_files_v2(files=uploads, uid='test-uid')
    assert calls and calls[0][0] == 'archive'
    if archive_fails:
        module.enqueue_sync_job.assert_not_called()
        module.start_background_task.assert_not_called()
        jobs.mark_job_completed.assert_not_called()
    else:
        # Batch is off in this harness and legacy is retired: archive still runs before the refusal.
        assert response.status_code == 409


def test_visibility_resume_keeps_the_existing_live_capture_wall_clock_gap():
    timeline = CaptureTimeline(sample_rate=16000)
    first, _, _ = timeline.accept(bytes(320), arrival_wall=1000.01, arrival_monotonic=1.01)
    resumed, _, anchored = timeline.accept(bytes(320), arrival_wall=1060.01, arrival_monotonic=61.01)
    assert anchored
    assert timeline.wall(first) == pytest.approx(1000.0)
    assert timeline.wall(resumed) == pytest.approx(1060.0)


@pytest.mark.asyncio
async def test_mobile_lease_preserves_shared_live_demand_and_visibility_tracking(monkeypatch):
    monkeypatch.setattr(
        receiver_module,
        'resolve_ondemand_config',
        lambda: SimpleNamespace(gate_enabled=False),
    )
    receiver = object.__new__(ListenReceiver)

    def close_unstarted_publish(coro, **kwargs):
        # The real demand observer runs; external presence publishing is outside
        # this control-message contract and must stay hermetic.
        coro.close()
        return SimpleNamespace(done=lambda: True)

    receiver.host = SimpleNamespace(
        onboarding_handler=None,
        use_custom_stt=False,
        state=ListenSessionState(),
        refresh_mobile_batch_admission=Mock(return_value=True),
        asend_event=AsyncMock(),
        spawn=close_unstarted_publish,
    )
    receiver.live_demand = LiveDemandRouting(receiver, eligible=True)
    for visible in (False, True):
        await receiver._handle_text(
            json.dumps(
                {
                    'type': 'client_state',
                    'foreground': True,
                    'transcript_visible': visible,
                    'mobile_batch_capability_v1': True,
                }
            )
        )
        assert receiver.live_demand.policy.state == ('visible' if visible else 'hidden')
        event = receiver.host.asend_event.call_args.args[0]
        assert event.status == 'mobile_batch_admission'
        assert event.mobile_standard_batch is True
    assert receiver.host.state.realtime_demand.reports == 2
    assert receiver.host.refresh_mobile_batch_admission.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('budget_seconds', [None, 1.75])
async def test_ingest_deadline_logs_only_operation_and_duration(
    mobile_sync_router, monkeypatch, caplog, budget_seconds
):
    from utils.sync import capture_receipt_telemetry

    module, _, bytes_io = mobile_sync_router
    # The fast-path fixture stubs the observability package. Exercise the real logger.
    intake = module.go_session_intake
    monkeypatch.setattr(intake, 'log_ingest_failure', log_ingest_failure)
    monkeypatch.setattr(intake, 'step0_session_cohort_contains', lambda uid: False)
    monkeypatch.setattr(intake, 'production_session_cohort', lambda: True)
    monkeypatch.setattr(intake, 'valid_uid', lambda uid: True)
    monkeypatch.setattr(intake, 'warm_go_intake', AsyncMock())
    monkeypatch.setattr(intake, 'external_intake_open', lambda: True)
    monkeypatch.setattr(intake, 'external_bucket_contains', lambda uid: True)
    client = Client(project='test-project', credentials=AnonymousCredentials())
    batch_get = Mock(side_effect=DeadlineExceeded('private-message private-document 192.0.2.1'))
    client._firestore_api_internal = SimpleNamespace(batch_get_documents=batch_get)
    store = SimpleNamespace(namespace='test', client=client)
    monkeypatch.setattr(intake, '_default_pin_store', lambda: store)
    filename = 'audio_omimobilebatch001_opus_16000_1_fs160_1000.bin'
    uploads = [UploadFile(filename=filename, file=bytes_io(b'original'))]
    budget = ListReadBudget(deadline_monotonic=budget_seconds, clock=lambda: 0) if budget_seconds else None
    token = request_read_budget.set(budget)
    try:
        response = await module.sync_local_files_v2(files=uploads, uid='test-uid')
    finally:
        request_read_budget.reset(token)
    assert response.status_code == 503
    assert response.headers['Retry-After'] == '30'
    assert json.loads(response.body)['code'] == 'sync_batch_unavailable'
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2] == (
        'sync_batch_unavailable',
        'go_pin_unavailable',
    )
    batch_get.assert_called_once()
    assert batch_get.call_args.kwargs['timeout'] == (budget_seconds or 2)
    assert batch_get.call_args.kwargs['retry'] is (FIRESTORE_NO_RETRY if budget else None)
    document_id = hashlib.sha256(b'test-uid').hexdigest()
    (line,) = [r.message for r in caplog.records if 'event=sync_ingest outcome=failed' in r.message]
    exception = 'ListReadBudgetExhausted' if budget else 'DeadlineExceeded'
    assert f'exception_type={exception} operation=utils.batch_pipeline.go_session_intake.owner_pin:' in line
    assert ' rpc=batch_get_documents ' in line
    assert line.split('elapsed_ms=')[-1].isdigit()
    for private in ('test-uid', document_id, filename, 'private-message', 'private-document', '192.0.2.1'):
        assert private not in line
