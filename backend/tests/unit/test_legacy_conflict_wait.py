"""Legacy conflict pacing and parts custody on a late session mismatch, through the real router and Record upload code.

Only edges outside the decision are faked (Firestore, workerd, allowance, coverage decode).
"""

# pyright: reportPrivateUsage=false

from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
import json
import shutil
import time
import uuid

from fastapi.responses import JSONResponse
import pytest

from config import batch_pipeline_refused_speech as speech_config, go_batch
from config.policy import BatchUnitPolicy
from database import _client, record_wal_duplicate, sync_capture_clock
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import FirestoreStore, FirestoreTransaction
from routers import sync as router
from tests.unit.fixtures import strict_firestore_transaction as fake
from tests.unit.test_go_intake_pause import (  # noqa: F401  (pytest fixture)
    OPEN,
    clock,  # pyright: ignore[reportUnusedImport]
    serving,
)
from tests.unit.test_sync_capture_time_skew import (  # noqa: F401  (pytest fixtures)
    _default_skew,  # pyright: ignore[reportUnusedImport]
    client,  # pyright: ignore[reportUnusedImport]
)
from utils.batch_pipeline import go_session, go_session_intake, intake, live_upload
from utils.batch_pipeline import record_wal_device_shadow
from utils.sync import content_id, receipt_clock
from utils.sync.upload_response_attribution import attribute

UID, CID, FIRST, SESSION, DEVICE = 'synthetic-uid', 'later', 'first', 'session', 'ios_0123abcd'
BODY = b'\x03\x00\x00\x00abc'
NOW = datetime.now(timezone.utc).timestamp()
HANDLE = 'bp_go_' + 'a' * 64

USER_KEY = ('users', UID)
ROW_KEY = (*USER_KEY, 'conversations', CID)
BINDING_KEY = (*USER_KEY, 'recording_sessions', SESSION)
PIN_KEY = ('batch_pipeline_prod_owners', privacy_owner_key(UID))
CONFLICT = {'code': 'record_capture_conflict', 'detail': 'Retain local audio', 'retryable': False}


CONTENT_NAME = f'audio_omi_opus_16000_1_fs160_{NOW - 7200:.0f}.bin'


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv('SYNC_PART_CUSTODY', 'false')
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')


def _rows() -> dict[tuple[str, ...], dict[str, Any]]:
    return {
        USER_KEY: {'private_cloud_sync_enabled': True, 'data_protection_level': 'standard'},
        ROW_KEY: {
            'record_lane_owner': 'batch_live_v1',
            'client_device_id': DEVICE,
            'private_cloud_sync_enabled': True,
            'source': 'omi',
            'status': 'completed',
            'language': 'en',
            'record_audio_closed': True,
            'record_upload_revision': 2,
        },
        BINDING_KEY: {'uid': UID, 'recording_session_id': SESSION, 'conversation_id': FIRST},
        PIN_KEY: {'batch_engine': 'go', 'batch_engine_epoch': 3, 'go_batch_external': True},
    }


@dataclass
class Case:
    headers: dict[str, str] = field(default_factory=dict)


class World(FirestoreStore):
    def run_read_only(self, body, *, deadline=None):
        view = FirestoreTransaction(
            self.client,
            self.namespace,
            self.client.transaction(),
            read_budget=SimpleNamespace(timeout=lambda ceiling: min(ceiling, 3)),  # the fake's point-read ceiling
        )
        return body(view)


@dataclass
class Answer:
    status: int
    headers: dict[str, str]
    body: bytes
    attribution: tuple[Any, ...]
    reads: int
    staged: int
    hashed: int


def _replay_snapshot(store, body, reads, **_):
    # The SDK begins this read-only transaction by RPC. Its reads and budget checks are unchanged.
    reads.work.deadline = min(reads.work.deadline, time.monotonic() + 3)
    return body(FirestoreTransaction(store.client, store.namespace, store.client.transaction(), read_budget=reads))


@pytest.fixture
def send(client, monkeypatch, clock):
    retained_offsets = receipt_clock.retained_source_offsets
    stage = router._retrieve_file_paths_v2

    def run(case: Case, *, route='/v2/sync-local-files') -> Answer:
        with monkeypatch.context() as patch:
            serving(patch, clock, percent=100.0, intake={**OPEN, 'open': True})
            database = fake.StrictFirestore(_rows())
            for name in ('_firestore_client', '_data_plane_firestore_client'):
                patch.setattr(_client, name, database)
            patch.setattr(sync_capture_clock, 'get_firestore_client', lambda: database)

            def store(namespace, **_):
                return World(namespace, firestore_client=database)

            for module in (live_upload, intake):
                patch.setattr(module, 'FirestoreStore', store)
            patch.setattr(intake, 'shadow_from_env', lambda primary: primary)
            patch.setattr(go_session_intake, '_default_pin_store', lambda: store('batch_pipeline_prod'))
            patch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
            policy = BatchUnitPolicy(batch_enabled=True)
            patch.setattr(router, 'resolve_batch_policy', lambda uid: policy)
            patch.setattr(router, 'ramp_admission_policy', lambda uid, policy, **_: policy)
            patch.setattr(router, 'resolve_transcription_allowance', lambda *_, **__: Mock(managed=True, reason='paid'))
            patch.setattr(router, 'has_transcription_credits', lambda *_, **__: True)
            patch.setattr(router, 'cloud_admission_upload_scope', lambda *_: None)
            patch.setattr(router, 'memoized_record_wait', AsyncMock(return_value=None))
            patch.setenv('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', 'true')
            patch.setenv('GO_BATCH_RECORD_WAL_ROUTE', 'on')
            patch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'x' * 32)
            patch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
            patch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'test')
            assert go_batch.session_log_configured()
            patch.setattr(
                go_session,
                'status',
                lambda uid, handle, **_: {
                    'job_id': handle,
                    'status': 'completed',
                    'total_files': 1,
                    'total_segments': 1,
                    'poll_after_ms': 0,
                    'lane': 'fresh',
                },
            )
            patch.setattr(
                intake,
                'admit_session_upload',
                AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': HANDLE, 'status': 'queued'})),
            )
            patch.setattr(record_wal_duplicate, 'read_snapshot', _replay_snapshot)
            patch.setattr(live_upload.record_wal_sample, 'observe', AsyncMock())
            # Clock and random identity differ between two requests by design.
            patch.setattr(live_upload, 'format_datetime', lambda *_, **__: 'fixed')
            patch.setattr(router, '_uuid', SimpleNamespace(uuid4=lambda: uuid.UUID(int=7)))
            staging, hashing, reads, answers = (
                Mock(side_effect=stage),
                Mock(side_effect=content_id._file_digests),
                [],
                [],
            )
            patch.setattr(router, '_retrieve_file_paths_v2', staging)
            patch.setattr(router, 'compute_sync_content_id', content_id.compute_sync_content_id)
            patch.setattr(router, 'compute_sync_content_ids', content_id.compute_sync_content_ids)
            patch.setattr(content_id, '_file_digests', hashing)
            patch.setattr(router, 'retained_source_offsets', retained_offsets)
            for kind, method in (
                (fake.StrictFirestoreDocument, 'get'),
                (fake.StrictFirestoreIdQuery, 'stream'),
                (fake.StrictFirestoreKeyRangeProbe, 'get'),
            ):
                original = getattr(kind, method)

                def counted(self, *args, _original=original, **kwargs):
                    reads.append(self._path if hasattr(self, '_path') else self.path)
                    return _original(self, *args, **kwargs)

                patch.setattr(kind, method, counted)
            conflict = live_upload._custody_conflict

            def observed(*args):
                answers.append(conflict(*args))
                return answers[-1]

            patch.setattr(live_upload, '_custody_conflict', observed)
            shutil.rmtree('syncing', ignore_errors=True)
            response = client.post(
                route,
                params={'conversation_id': CID, 'recording_session_id': SESSION},
                headers={
                    'X-App-Platform': 'ios',
                    'X-App-Build': '1901',
                    'X-Device-Id-Hash': '0123abcd',
                    **case.headers,
                },
                files=[('files', (name, BODY, 'application/octet-stream')) for name in (CONTENT_NAME,)],
            )
            return Answer(
                response.status_code,
                dict(response.headers),
                response.content,
                (*attribute(answers[-1]), *getattr(answers[-1], '_closed_rollover', ())) if answers else (),
                len(reads),
                staging.call_count,
                hashing.call_count,
            )

    return run


def test_parts_custody_outside_go_speech_sample(send, monkeypatch):
    from utils.batch_pipeline import recording_parts

    monkeypatch.setattr(speech_config, 'GO_ACCOUNT_PERCENT', 0)
    receipt = {'job_id': 'part_' + 'a' * 64, 'status': 'processing'}
    offer = Mock(return_value=(receipt, False, [], {}))
    monkeypatch.setattr(recording_parts, 'take', offer)
    off = send(Case())
    assert off.status == 409
    offer.assert_not_called()
    monkeypatch.setenv('SYNC_PART_CUSTODY', 'true')
    on = send(Case())
    assert (on.status, on.staged) == (202, 1)
    offer.assert_called_once()
    assert offer.call_args.args[1:4] == (UID, CID, SESSION)
    offer.side_effect = ValueError('recording changed')
    refused = send(Case())
    assert (refused.status, refused.body) == (409, off.body)
    assert offer.call_count == 2


@pytest.mark.parametrize('route', ['/v2/sync-local-files', '/v2/capture-receipts/upload'])
@pytest.mark.parametrize('platform,build', [('ios', '1874'), ('android', '1851')])
def test_legacy_conflict_paces_only_the_recording(send, client, monkeypatch, route, platform, build):
    # Exclude asynchronous device-shadow reads from the admission read count.
    monkeypatch.setattr(record_wal_device_shadow, 'launch', Mock())
    # Start with expanded multipart files on the sparse route.
    monkeypatch.setitem(client.app.dependency_overrides, router.shared_receipt_http.expand_upload, lambda: None)
    case = Case(headers={'X-App-Platform': platform, 'X-App-Build': build})
    monkeypatch.delenv('SYNC_LEGACY_CONFLICT_WAIT_ENABLED', raising=False)
    answer = send(case, route=route)
    assert answer.status == 503
    assert json.loads(answer.body) == {
        'code': 'record_capture_pending',
        'detail': 'Retain local audio',
        'retry_after_seconds': 1800,
    }
    assert int(answer.headers['content-length']) == len(answer.body)
    assert answer.headers['retry-after'] == 'fixed'
    assert answer.headers['x-omi-record-retry'] == 'missing-jobs-v1'
    # The stored device is iOS, so Android fails the owner check before session lookup.
    branch = 'session_mismatch' if platform == 'ios' else 'owner_context_mismatch'
    assert answer.attribution[:3] == ('503', 'record_capture_conflict', branch)

    monkeypatch.setenv('SYNC_LEGACY_CONFLICT_WAIT_ENABLED', 'off')
    original = send(case, route=route)
    assert original.status == 409 and json.loads(original.body) == CONFLICT
    assert 'retry-after' not in original.headers
    assert (answer.reads, answer.staged, answer.hashed) == (original.reads, original.staged, original.hashed)


@pytest.mark.parametrize('platform,build', [('android', '1877'), ('ios', '1898'), ('ios', ''), ('web', '1874')])
def test_daily_retry_and_unknown_clients_keep_conflict(send, platform, build):
    answer = send(Case(headers={'X-App-Platform': platform, 'X-App-Build': build}))
    assert answer.status == 409 and json.loads(answer.body) == CONFLICT


def test_legacy_pacing_does_not_change_privacy_refusal():
    refusal = JSONResponse(status_code=409, content={'code': 'record_capture_privacy_blocked'})
    assert live_upload.pace_legacy_conflict(refusal, 'ios', '1874', enabled=True) is refusal
    assert refusal.status_code == 409


def test_legacy_conflict_uses_admission_switch_until_next_request(send, monkeypatch):
    key = 'SYNC_LEGACY_CONFLICT_WAIT_ENABLED'
    monkeypatch.delenv(key, raising=False)
    conflict = live_upload._custody_conflict

    def rollback_during_admission(*args):
        monkeypatch.setenv(key, 'false')
        return conflict(*args)

    monkeypatch.setattr(live_upload, '_custody_conflict', rollback_during_admission)
    case = Case(headers={'X-App-Build': '1874'})
    assert send(case).status == 503
    assert send(case).status == 409
