"""The early session-mismatch 409 answers exactly as the full upload route does, without staging or hashing.

Every case runs the same request twice over the same stored state through the real router, intake and Record
upload code: once with the switch on, once off. Only edges outside the decision are faked (Firestore, workerd,
allowance, coverage decode).
"""

# pyright: reportPrivateUsage=false

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
import asyncio
import hashlib
import json
import shutil
import time
import uuid

from fastapi.responses import JSONResponse
import pytest

from config import batch_pipeline_refused_speech as speech_config, go_batch, reliability_experiments
from config.policy import BatchUnitPolicy
from config.record_audio import record_identity
from config.record_wal_duplicate import MERGE_TARGET_FIELD, RECEIPT_FIELD, SETTLED_FIELD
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
from utils.batch_pipeline import early_session_conflict as early, go_session, go_session_intake, intake, live_upload
from utils.batch_pipeline import record_wal_device_shadow
from utils.sync import content_id, receipt_clock
from utils.sync.capture_manifest import issue_capture_manifest
from utils.sync.content_id import sync_content_id_from_claims
from utils.sync.upload_response_attribution import attribute

UID, CID, FIRST, SESSION, DEVICE = 'synthetic-uid', 'later', 'first', 'session', 'ios_0123abcd'
RECORD, _ = record_identity(UID, CID)
BODY = b'\x03\x00\x00\x00abc'
NOW = datetime.now(timezone.utc).timestamp()
HANDLE = 'bp_go_' + 'a' * 64

USER_KEY = ('users', UID)
ROW_KEY = (*USER_KEY, 'conversations', CID)
BINDING_KEY = (*USER_KEY, 'recording_sessions', SESSION)
PIN_KEY = ('batch_pipeline_prod_owners', privacy_owner_key(UID))
CONFLICT = {'code': 'record_capture_conflict', 'detail': 'Retain local audio', 'retryable': False}


def _name(age: float = 7200, prefix: str = 'audio_omi_opus_16000_1_fs160') -> str:
    return f'{prefix}_{NOW - age:.0f}.bin'


def _ledger(content: str) -> tuple[str, ...]:
    return (*USER_KEY, 'sync_content_ledger', content)


CONTENT_NAME = _name()


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv('SYNC_PART_CUSTODY', 'false')
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')


def _content(name: str = CONTENT_NAME) -> str:
    return sync_content_id_from_claims(UID, [(name, hashlib.sha256(BODY).hexdigest())])


ANCHOR = {'version': 1, 'offset': 0.0, 'raw_end': NOW, 'received_at': NOW}


def _anchor() -> tuple[str, ...]:
    return (*USER_KEY, 'sync_assignment', 'capture-clock-' + hashlib.sha256(f'file:{_content()}'.encode()).hexdigest())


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
    status: int
    outcome: str
    code: str | None = None
    rows: Callable[[dict[tuple[str, ...], dict[str, Any]]], Any] = lambda rows: None
    names: tuple[str, ...] = (CONTENT_NAME,)
    params: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    intake_open: bool = True
    # Runs the real wait/coverage answer instead of a fixed 202.
    real_answer: bool = False
    retry_mark: bool = False


HIT = 'early_409_hit'
GO_RECEIPT = {'engine': 'go', 'status': 'go_session_receipt', 'job_id': HANDLE, 'engine_epoch': 3}


LIVE = {
    'status': 'in_progress',
    'created_at': datetime.fromtimestamp(NOW - 9000, timezone.utc),
    'record_audio_closed': False,
    'server_batch_only': True,
    'external_data': {'recording_session_id': SESSION},
}
OLD_NAME = _name(4 * 86400)


def _open_recording(bound_to):
    def rows(state):
        state[ROW_KEY].update(LIVE)
        state[BINDING_KEY]['conversation_id'] = bound_to

    return rows


def _settled_here(rows):
    """These exact bytes were settled as a duplicate of this recording: the full route replays that receipt."""
    finished = datetime.fromtimestamp(NOW - 3000, timezone.utc)
    rows[ROW_KEY].update(
        {
            SETTLED_FIELD: True,
            'finished_at': finished,
            'external_data': {'recording_session_id': SESSION},
        }
    )
    job, scope, file_id = 'bp_' + RECORD, 'd' * 64, 'e' * 64
    expires = datetime.fromtimestamp(NOW + 86400, timezone.utc)
    binding = record_wal_duplicate.handoff.identity([2, finished.isoformat(), 'omi', DEVICE, SESSION, 'standard'])
    owned = {'owner_id': UID, 'conversation_id': CID, 'privacy_generation': 0, 'scope': scope, 'expires_at': expires}
    reply = {
        'job_id': job,
        'status': 'completed',
        'total_files': 1,
        'total_segments': 1,
        'poll_after_ms': 0,
        'lane': 'fresh',
    }
    intakes = 'batch_pipeline_prod_intakes'
    rows[intakes, 'wal_duplicate_terminal_' + job] = {
        **owned,
        'kind': record_wal_duplicate.TERMINAL_KIND,
        'binding': binding,
        'reply': reply,
    }
    rows[intakes, 'wal_duplicate_' + file_id] = {**owned, 'kind': RECEIPT_FIELD}
    rows[_ledger(_content())] = {
        'dispatch_protocol': 'batch_v1',
        'record_content_id': RECORD,
        'job_id': job,
        'expires_at': expires,
        RECEIPT_FIELD: {'scope': scope, 'privacy_generation': 0, 'file_ids': [file_id], 'claim_digest': None},
    }


def _put(content, row):
    return lambda rows: rows.__setitem__(_ledger(content()), row)


def _patch(key, **fields):
    return lambda rows: rows[key].update(fields)


CASES = {
    # Certain refusals: answered early.
    'session_mismatch': Case(409, HIT, 'record_capture_conflict'),
    'binding_missing': Case(409, HIT, 'record_capture_conflict', lambda rows: rows.pop(BINDING_KEY)),
    'two_files_of_one_recording': Case(409, HIT, 'record_capture_conflict', names=(_name(), _name(7100))),
    'claimed_end_in_the_future': Case(
        409, HIT, 'record_capture_conflict', params={'audio_start_seconds': NOW - 7200, 'audio_end_seconds': NOW + 9999}
    ),
    'same_bytes_accepted_as_an_ordinary_go_file': Case(
        409, HIT, 'record_capture_conflict', _put(_content, dict(GO_RECEIPT))
    ),
    'same_bytes_in_a_python_batch_receipt': Case(
        409, HIT, 'record_capture_conflict', _put(_content, {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_other'})
    ),
    'same_bytes_settled_for_another_recording': Case(
        409,
        HIT,
        'record_capture_conflict',
        _put(_content, {'dispatch_protocol': 'batch_v1', 'record_content_id': 'other', RECEIPT_FIELD: {'scope': 's'}}),
    ),
    'a_sibling_file_covered_by_this_recording': Case(
        409,
        HIT,
        'record_capture_conflict',
        _put(lambda: 'sibling', {'dispatch_protocol': 'batch_v1', 'record_content_id': RECORD}),
    ),
    'same_bytes_covered_by_this_recording': Case(
        409,
        HIT,
        'record_capture_conflict',
        _put(_content, {'dispatch_protocol': 'batch_v1', 'record_content_id': RECORD}),
    ),
    'four_days_old': Case(409, HIT, 'record_capture_conflict', names=(OLD_NAME,)),
    'open_recording_bound_elsewhere': Case(
        409, HIT, 'record_capture_conflict', _open_recording(FIRST), real_answer=True
    ),
    # SCA-10615: a live recording that is still open has no jobs yet. The phone must keep retrying.
    'open_recording': Case(
        503, 'binding', 'record_capture_pending', _open_recording(CID), real_answer=True, retry_mark=True
    ),
    'open_recording_four_days_old': Case(
        503,
        'binding',
        'record_capture_pending',
        _open_recording(CID),
        names=(OLD_NAME,),
        real_answer=True,
        retry_mark=True,
    ),
    # Everything else is the full route's decision.
    'same_bytes_settled_as_a_duplicate_here': Case(202, 'record', rows=_settled_here),
    'valid_upload': Case(202, 'binding', rows=_patch(BINDING_KEY, conversation_id=CID)),
    'invalid_binding': Case(409, 'binding', 'record_capture_conflict', _patch(BINDING_KEY, uid='someone-else')),
    'account_deleted': Case(
        409, 'error', 'sync_batch_privacy_blocked', lambda rows: rows.update({('account_deletions', UID): {}})
    ),
    'account_privacy_off': Case(
        409, 'error', 'sync_batch_privacy_blocked', _patch(USER_KEY, private_cloud_sync_enabled=False)
    ),
    'recording_privacy_off': Case(
        409, 'error', 'sync_batch_privacy_blocked', _patch(ROW_KEY, private_cloud_sync_enabled=False)
    ),
    'recording_uses_custom_stt': Case(
        409, 'error', 'sync_batch_privacy_blocked', _patch(ROW_KEY, uses_custom_stt=True)
    ),
    'conversation_deleted': Case(409, 'error', 'sync_batch_privacy_blocked', _patch(ROW_KEY, deleted=True)),
    'owner_cancelled_these_bytes': Case(
        202, 'receipt', rows=_put(_content, {'status': 'owner_cancelled', 'job_id': 'bp_cancelled'})
    ),
    'prior_go_receipt_for_this_recording': Case(
        202,
        'receipt',
        rows=_put(_content, {**GO_RECEIPT, 'record_content_id': RECORD, 'privacy_generation': 0}),
    ),
    'go_owns_this_recording': Case(
        409, 'receipt', 'record_capture_conflict', _put(lambda: RECORD, {**GO_RECEIPT, 'kind': 'native_record'})
    ),
    'more_receipts_than_the_check_reads': Case(
        409,
        'receipt',
        'record_capture_conflict',
        lambda rows: rows.update(
            {_ledger(f'sibling{n}'): {'dispatch_protocol': 'batch_v1', 'record_content_id': RECORD} for n in range(4)}
        ),
    ),
    'retained_merge': Case(
        409, 'record', 'record_capture_privacy_blocked', _patch(ROW_KEY, **{MERGE_TARGET_FIELD: 'survivor'})
    ),
    'ordinary_sync_conversation': Case(
        409, 'record', 'record_capture_conflict', _patch(ROW_KEY, record_lane_owner='batch_sync_v1')
    ),
    'unowned_conversation': Case(202, 'record', rows=_patch(ROW_KEY, record_lane_owner=None)),
    'other_device': Case(409, 'record', 'record_capture_conflict', _patch(ROW_KEY, client_device_id='other')),
    'other_source': Case(409, 'record', 'record_capture_conflict', _patch(ROW_KEY, source='phone')),
    'python_owner': Case(409, 'owner', 'record_capture_conflict', lambda rows: rows.pop(PIN_KEY)),
    'python_owner_prior_batch_receipt': Case(
        409,
        'owner',
        'sync_content_in_progress',
        lambda rows: (
            rows.pop(PIN_KEY),
            rows.__setitem__(_ledger(_content()), {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_other'}),
        ),
    ),
    'go_intake_paused': Case(409, 'request', 'record_capture_conflict', intake_open=False),
    'user_byok': Case(503, 'owner', 'sync_batch_unavailable', _patch(USER_KEY, byok={'active': True})),
    'these_bytes_have_a_repaired_clock': Case(202, 'clock_anchor', rows=lambda rows: rows.update({_anchor(): ANCHOR})),
    'another_file_has_a_repaired_clock': Case(
        409,
        'clock_anchor',
        'record_capture_conflict',
        lambda rows: rows.update({(*USER_KEY, 'sync_assignment', 'capture-clock-other'): ANCHOR}),
    ),
    'manifest_for_other_bytes': Case(
        422, 'request', 'capture_manifest_mismatch', headers={'X-Omi-Sync-Capture-Manifest': 'signed'}
    ),
    'repair_bundle': Case(409, 'request', 'sync_repair_bundle_changed', params={'repair_job_id': 'bp_original'}),
    'mixed_recordings': Case(
        409,
        'request',
        'record_capture_conflict',
        names=(_name(), _name(7100, 'audio_omi_opus_16000_1_fs320')),
    ),
    'recent_upload': Case(202, 'request', names=(_name(600),)),
    'recovery_grant': Case(
        409,
        'request',
        'record_capture_conflict',
        headers={'X-Omi-Wal-Coverage-Recovery': 'not-a-grant'},
    ),
    'malformed_timestamp': Case(400, 'error', 'invalid_capture_time', names=('audio_omi_opus_16000_1_fs160_x.bin',)),
    'future_timestamp': Case(400, 'request', 'invalid_capture_time', names=(_name(-86400),)),
    'repeated_name': Case(400, 'request', 'invalid_file', names=(_name(), _name())),
}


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
    outcome: str
    reads: int
    staged: int
    hashed: int


def _replay_snapshot(store, body, reads, **_):
    # The SDK begins this read-only transaction by RPC. Its reads and budget checks are unchanged.
    reads.work.deadline = min(reads.work.deadline, time.monotonic() + 3)
    return body(FirestoreTransaction(store.client, store.namespace, store.client.transaction(), read_budget=reads))


def _outcomes() -> dict[str, float]:
    return {
        sample.labels['outcome'] if sample.labels['outcome'] == HIT else sample.labels['reason']: sample.value
        for metric in early.OUTCOMES.collect()
        for sample in metric.samples
        if sample.name.endswith('_total')
    }


@pytest.fixture
def send(client, monkeypatch, clock):
    retained_offsets = receipt_clock.retained_source_offsets
    stage = router._retrieve_file_paths_v2

    def run(case: Case, *, switch: bool, route='/v2/sync-local-files') -> Answer:
        with monkeypatch.context() as patch:
            serving(patch, clock, percent=100.0, intake={**OPEN, 'open': case.intake_open})
            rows = _rows()
            case.rows(rows)
            database = fake.StrictFirestore(rows)
            for name in ('_firestore_client', '_data_plane_firestore_client'):
                patch.setattr(_client, name, database)
            patch.setattr(sync_capture_clock, 'get_firestore_client', lambda: database)

            def store(namespace, **_):
                return World(namespace, firestore_client=database)

            for module in (early, live_upload, intake):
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
            patch.setenv('SYNC_EARLY_SESSION_CONFLICT_ENABLED', 'true' if switch else 'false')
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
            # A matching binding leaves the decision under test; its decode and coverage proof are not.
            if not case.real_answer:
                queued = JSONResponse(status_code=202, content={'job_id': 'bp_x', 'status': 'queued'})
                patch.setattr(live_upload, '_answer_registered_upload', AsyncMock(return_value=queued))
            patch.setattr(
                intake,
                'admit_session_upload',
                AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': HANDLE, 'status': 'queued'})),
            )
            patch.setattr(record_wal_duplicate, 'read_snapshot', _replay_snapshot)
            if 'X-Omi-Sync-Capture-Manifest' in case.headers:
                signed = issue_capture_manifest(UID, DEVICE, CID, [{'name': CONTENT_NAME, 'sha256': '0' * 64}])
                case.headers['X-Omi-Sync-Capture-Manifest'] = signed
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
            before = _outcomes()
            response = client.post(
                route,
                params={'conversation_id': CID, 'recording_session_id': SESSION, **case.params},
                headers={
                    'X-App-Platform': 'ios',
                    'X-App-Build': '1901',
                    'X-Device-Id-Hash': '0123abcd',
                    **case.headers,
                },
                files=[('files', (name, BODY, 'application/octet-stream')) for name in case.names],
            )
            after = _outcomes()
            [outcome] = [name for name in after if after[name] != before[name]]
            return Answer(
                response.status_code,
                dict(response.headers),
                response.content,
                (*attribute(answers[-1]), *getattr(answers[-1], '_closed_rollover', ())) if answers else (),
                outcome,
                len(reads),
                staging.call_count,
                hashing.call_count,
            )

    return run


@pytest.mark.parametrize('name', CASES)
def test_every_answer_is_byte_identical_with_the_switch_on_and_off(send, name):
    case = CASES[name]
    on, off = send(case, switch=True), send(case, switch=False)
    assert (on.status, on.headers, on.body) == (off.status, off.headers, off.body)
    assert off.outcome == 'disabled'
    assert (on.status, on.outcome) == (case.status, case.outcome), on.body
    if case.code is not None:
        assert f'"{case.code}"'.encode() in on.body
    if case.retry_mark:
        assert on.headers['x-omi-record-retry'] == 'missing-jobs-v1'
        assert on.headers['retry-after']


@pytest.mark.parametrize('jobs', [1, 4])
def test_a_session_mismatch_costs_ten_reads_and_no_staging_or_hashing(send, jobs):
    def recorded(rows):
        segments = [f'segment-{n}' for n in range(jobs)]
        rows['batch_pipeline_prod_intakes', 'bp_' + RECORD] = {'segment_ids': segments}
        rows.update({('batch_pipeline_prod_jobs', name): {'state': 'committed'} for name in segments})

    case = Case(409, HIT, rows=recorded)
    on, off = send(case, switch=True), send(case, switch=False)
    assert (on.status, on.headers, on.body) == (off.status, off.headers, off.body)
    assert (off.staged, off.hashed) == (1, 2)  # content id and clock-anchor key
    assert (on.staged, on.hashed) == (0, 0)
    # Billed reads after the admission gates both routes share, the early check's own included.
    assert (on.reads, off.reads) == (10, 19 + jobs)


@pytest.mark.parametrize('name', [name for name, case in CASES.items() if case.outcome == HIT])
def test_no_early_answer_stages_or_hashes(send, name):
    answer = send(CASES[name], switch=True)
    assert (answer.outcome, answer.staged, answer.hashed) == (HIT, 0, 0)


EARLY_LABELS = ('409', 'record_capture_conflict', 'session_mismatch', '-')
# The hash lets the full route blame the receipt instead. The client sees the same 409; only these labels differ.
RELABELLED = {
    'same_bytes_accepted_as_an_ordinary_go_file': 'content_receipt_conflict',
    'same_bytes_settled_for_another_recording': 'receipt_status_missing',
}


@pytest.mark.parametrize('name', [name for name, case in CASES.items() if case.outcome == HIT])
def test_attribution_differs_only_where_the_hash_finds_another_receipt(send, name):
    on, off = send(CASES[name], switch=True), send(CASES[name], switch=False)
    rollover = 'skip_missing_binding' if name == 'binding_missing' else 'skip_target'
    assert on.attribution == (*EARLY_LABELS, rollover, False, False)
    if name in RELABELLED:
        # The full route sets no rollover marker here.
        assert off.attribution == ('409', 'record_capture_conflict', RELABELLED[name], '-')
    else:
        assert off.attribution == on.attribution


@pytest.mark.parametrize('probe,outcome,early_probes', [('true', HIT, 1), ('false', 'clock_anchor', 0)])
def test_the_clock_probe_switch_also_stops_the_early_check(send, monkeypatch, probe, outcome, early_probes):
    monkeypatch.setenv(sync_capture_clock.PREFIX_PROBE_KILL_SWITCH_ENV, probe)
    probes = []
    get = fake.StrictFirestoreKeyRangeProbe.get
    monkeypatch.setattr(
        fake.StrictFirestoreKeyRangeProbe, 'get', lambda self, *a, **k: (probes.append(1), get(self, *a, **k))[1]
    )
    on = send(CASES['session_mismatch'], switch=True)
    assert (on.outcome, len(probes)) == (outcome, early_probes)
    off = send(CASES['session_mismatch'], switch=False)
    assert (on.status, on.headers, on.body) == (off.status, off.headers, off.body)
    if probe == 'false':
        assert probes == []
        assert (on.reads, on.staged, on.hashed) == (off.reads, off.staged, off.hashed)  # no read spent first


def _later_generation(rows):
    # Listen stamps the phone's recording id on every conversation it opens after a silence rollover.
    rows[ROW_KEY]['external_data'] = {'recording_origin_id': SESSION}


def test_an_upload_refused_early_is_accepted_once_a_late_session_change_may_act(send, monkeypatch):
    """No change accepts these uploads yet, so a stand-in accepts in its place."""
    current, active = live_upload._registered_record_response, []

    async def accepting(**request):
        if active:
            return JSONResponse(status_code=202, content={'job_id': 'bp_x', 'status': 'completed'})
        return await current(**request)

    monkeypatch.setattr(live_upload, '_registered_record_response', accepting)
    monkeypatch.setattr(early, 'late_session_may_act', lambda uid: uid in active)
    refused = send(CASES['session_mismatch'], switch=True)
    assert (refused.status, refused.outcome, refused.staged) == (409, HIT, 0)
    active.append(UID)
    accepted = send(CASES['session_mismatch'], switch=True)
    assert (accepted.status, accepted.outcome, accepted.staged) == (202, 'late_session', 1)


def _committed(rows):
    _later_generation(rows)
    rows['batch_pipeline_prod_intakes', 'bp_' + RECORD] = {'segment_ids': ['segment']}
    rows['batch_pipeline_prod_jobs', 'segment'] = {'state': 'committed'}


def test_an_account_the_late_rollover_switch_admits_reaches_the_step_that_accepts_its_audio(send, monkeypatch):
    admitted: set[str] = set()

    def rule(key, uid):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return key == reliability_experiments.LATE_ROLLOVER_UPLOAD_FLAG_KEY and uid in admitted
        return False  # as on the event loop, where an account's first check may miss its rule

    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': HANDLE, 'status': 'queued'}))
    monkeypatch.setattr(reliability_experiments, '_resolver', rule)
    monkeypatch.setattr(live_upload.late_rollover, 'accept', accept)
    refused = send(CASES['session_mismatch'], switch=True)
    assert (refused.status, refused.outcome) == (409, HIT)
    accept.assert_not_awaited()
    admitted.add(UID)
    accepted = send(CASES['session_mismatch'], switch=True)
    assert (accepted.status, accepted.outcome, accepted.staged) == (202, 'late_session', 1)
    accept.assert_awaited_once()


def test_a_change_that_accepts_these_uploads_must_update_the_hook(send, monkeypatch):
    """#29719 would accept this one inside this cohort. If this fails, ``late_session_may_act`` was not updated."""
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100')
    case = Case(409, HIT, rows=_committed)
    on, off = send(case, switch=True), send(case, switch=False)
    assert (on.status, on.headers, on.body) == (off.status, off.headers, off.body)


@pytest.mark.parametrize(
    'change,outcome',
    [
        (_patch(BINDING_KEY, conversation_id=CID), 'binding'),
        (_patch(ROW_KEY, record_lane_owner=None), 'record'),
    ],
    ids=['session_now_names_this_conversation', 'conversation_released'],
)
def test_a_refusal_is_not_remembered_when_the_conversation_changes(send, change, outcome):
    first, again = send(CASES['session_mismatch'], switch=True), send(CASES['session_mismatch'], switch=True)
    assert (first.status, first.outcome) == (again.status, again.outcome) == (409, HIT)
    assert first.reads == again.reads  # a repeat reads everything again
    accepted = send(Case(202, outcome, rows=change), switch=True)
    assert (accepted.status, accepted.outcome, accepted.staged) == (202, outcome, 1)


def test_a_changed_device_id_always_reaches_the_step_that_saves_its_audio(send, monkeypatch):
    """#29935 saves the refused file at this call, before the session check."""
    step = Mock()
    monkeypatch.setattr(record_wal_device_shadow, 'launch', step)
    assert send(CASES['session_mismatch'], switch=True).outcome == HIT
    step.assert_not_called()
    # The recording id is bound to an earlier conversation and is this conversation's own origin.
    changed = Case(
        409, 'record', rows=lambda rows: (_later_generation(rows), rows[ROW_KEY].update(client_device_id='ios_9'))
    )
    answer = send(changed, switch=True)
    assert (answer.outcome, answer.staged) == ('record', 1)
    step.assert_called_once()
    assert len(step.call_args.kwargs['paths']) == 1


@pytest.fixture
def speech_count(monkeypatch):
    """Every account pinned to Go is in the refused-speech sample. Returns what that count is asked to measure."""
    monkeypatch.setattr(speech_config, 'GO_ACCOUNT_PERCENT', 100)
    monkeypatch.setattr(speech_config, 'GO_ENDS_AT', time.time() + 86400)
    monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'true')
    launch, refusals = Mock(), Mock()
    monkeypatch.setattr(live_upload.refused_speech, 'launch', launch)
    monkeypatch.setattr(live_upload.refused_speech, 'count_refusal', refusals)

    def taken():
        found = [call.kwargs['go'] for call in launch.call_args_list], refusals.call_count
        launch.reset_mock()
        refusals.reset_mock()
        return found

    return taken


@pytest.mark.parametrize('name', [name for name, case in CASES.items() if case.outcome == HIT])
def test_the_refused_speech_count_loses_no_upload(send, speech_count, name):
    """The count covers sampled accounts pinned to Go, so the early check must leave all their uploads to it."""
    off, expected = send(CASES[name], switch=False), speech_count()
    on, found = send(CASES[name], switch=True), speech_count()
    assert (on.outcome, on.staged) == ('late_session', 1)
    assert found == expected
    assert found[1] == 1
    assert (on.status, on.headers, on.body, on.attribution) == (off.status, off.headers, off.body, off.attribution)
    if name == 'session_mismatch':
        assert found[0] == ['same']


@pytest.mark.parametrize('case', ['account', 'switch', 'ended'])
def test_a_go_account_outside_the_speech_sample_is_still_answered_early(send, speech_count, monkeypatch, case):
    assert send(CASES['session_mismatch'], switch=True).outcome == 'late_session'
    assert speech_count() == (['same'], 1)
    if case == 'switch':
        monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    else:
        monkeypatch.setattr(speech_config, 'GO_ACCOUNT_PERCENT' if case == 'account' else 'GO_ENDS_AT', 0)
    answer = send(CASES['session_mismatch'], switch=True)
    assert (answer.status, answer.outcome, answer.staged, answer.hashed) == (409, HIT, 0, 0)
    assert speech_count() == ([], 0)


def test_a_python_owner_still_reaches_the_speech_count(send, speech_count, monkeypatch):
    monkeypatch.setattr(speech_config, 'GO_ACCOUNT_PERCENT', 0)
    assert send(CASES['python_owner'], switch=True).outcome == 'owner'
    assert speech_count()[0] == [None]


def test_a_failed_read_takes_the_full_route(send, monkeypatch):
    expected = send(CASES['session_mismatch'], switch=False)
    monkeypatch.setattr(early, '_snapshot_verdict', Mock(side_effect=ConnectionError('synthetic')))
    answer = send(CASES['session_mismatch'], switch=True)
    assert answer.outcome == 'error'
    assert answer.staged == 1
    assert (answer.status, answer.headers, answer.body) == (expected.status, expected.headers, expected.body)


@pytest.mark.parametrize(
    'name, expected',
    [
        ('session_mismatch', None),  # early hit
        ('recent_upload', None),  # full-route 202
        ('manifest_for_other_bytes', None),  # full-route 422
        ('repair_bundle', ('repair', 'other')),
        ('mixed_recordings', ('mixed_recordings', 'session_mismatch')),
        ('go_intake_paused', ('go_intake_disabled', 'session_mismatch')),
        ('recovery_grant', ('coverage_recovery', 'session_mismatch')),
    ],
)
def test_only_full_route_conflicts_count_the_first_early_skip(send, monkeypatch, name, expected):
    counter = Mock()
    monkeypatch.setattr(early.upload_response_attribution, 'EARLY_MISSES', counter)
    answer = send(CASES[name], switch=True)
    assert answer.status == CASES[name].status
    if expected is None:
        counter.labels.assert_not_called()
    else:
        counter.labels.assert_called_once_with(*expected)
        counter.labels.return_value.inc.assert_called_once_with()


def test_early_skip_never_labels_unlisted_values(monkeypatch):
    attribution = early.upload_response_attribution
    counter = Mock()
    monkeypatch.setattr(attribution, 'EARLY_MISSES', counter)
    attribution.begin('/v2/sync-local-files').finish(JSONResponse({}, status_code=409), early_skip='synthetic_uid')
    counter.labels.assert_not_called()


def test_parts_custody_outside_go_speech_sample(send, monkeypatch):
    from utils.batch_pipeline import recording_parts

    monkeypatch.setattr(speech_config, 'GO_ACCOUNT_PERCENT', 0)
    receipt = {'job_id': 'part_' + 'a' * 64, 'status': 'processing'}
    offer = Mock(return_value=(receipt, False, [], {}))
    monkeypatch.setattr(recording_parts, 'take', offer)
    off = send(CASES['session_mismatch'], switch=True)
    assert (off.status, off.outcome, off.staged, off.hashed) == (409, HIT, 0, 0)
    offer.assert_not_called()
    monkeypatch.setenv('SYNC_PART_CUSTODY', 'true')
    on = send(CASES['session_mismatch'], switch=True)
    assert (on.status, on.outcome, on.staged) == (202, 'late_session', 1)
    offer.assert_called_once()
    assert offer.call_args.args[1:4] == (UID, CID, SESSION)
    offer.side_effect = ValueError('recording changed')
    refused = send(CASES['session_mismatch'], switch=True)
    assert (refused.status, refused.body) == (409, off.body)
    assert offer.call_count == 2


@pytest.mark.parametrize('route', ['/v2/sync-local-files', '/v2/capture-receipts/upload'])
@pytest.mark.parametrize('early_enabled', [True, False])
@pytest.mark.parametrize('platform,build', [('ios', '1874'), ('android', '1851')])
def test_legacy_conflict_paces_only_the_recording(send, client, monkeypatch, route, early_enabled, platform, build):
    # Exclude asynchronous device-shadow reads from the admission read count.
    monkeypatch.setattr(record_wal_device_shadow, 'launch', Mock())
    # Start with expanded multipart files on the sparse route.
    monkeypatch.setitem(client.app.dependency_overrides, router.shared_receipt_http.expand_upload, lambda: None)
    case = Case(409, HIT, headers={'X-App-Platform': platform, 'X-App-Build': build})
    monkeypatch.delenv('SYNC_LEGACY_CONFLICT_WAIT_ENABLED', raising=False)
    answer = send(case, switch=early_enabled, route=route)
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
    original = send(case, switch=early_enabled, route=route)
    assert original.status == 409 and json.loads(original.body) == CONFLICT
    assert 'retry-after' not in original.headers
    assert (answer.reads, answer.staged, answer.hashed) == (original.reads, original.staged, original.hashed)


@pytest.mark.parametrize('platform,build', [('android', '1877'), ('ios', '1898'), ('ios', ''), ('web', '1874')])
def test_daily_retry_and_unknown_clients_keep_conflict(send, platform, build):
    answer = send(Case(409, HIT, headers={'X-App-Platform': platform, 'X-App-Build': build}), switch=True)
    assert answer.status == 409 and json.loads(answer.body) == CONFLICT


def test_legacy_pacing_does_not_change_privacy_refusal():
    refusal = JSONResponse(status_code=409, content={'code': 'record_capture_privacy_blocked'})
    assert live_upload.pace_legacy_conflict(refusal, 'ios', '1874', enabled=True) is refusal
    assert refusal.status_code == 409


@pytest.mark.parametrize('early_enabled', [True, False])
def test_legacy_conflict_uses_admission_switch_until_next_request(send, monkeypatch, early_enabled):
    key = 'SYNC_LEGACY_CONFLICT_WAIT_ENABLED'
    monkeypatch.delenv(key, raising=False)
    original = early.refusal

    async def rollback_during_admission(**kwargs):
        monkeypatch.setenv(key, 'false')
        return await original(**kwargs)

    monkeypatch.setattr(early, 'refusal', rollback_during_admission)
    case = Case(409, HIT, headers={'X-App-Build': '1874'})
    assert send(case, switch=early_enabled).status == 503
    assert send(case, switch=early_enabled).status == 409
