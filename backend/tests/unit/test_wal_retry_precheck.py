"""Exercise both authenticated metadata routes and the unchanged multipart decision."""

import hashlib
import time
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.api_core.exceptions import Aborted

from config.policy import BatchUnitPolicy
from config.record_wal_duplicate import RETAINED_DONORS_FIELD
from database.batch_pipeline_store import FirestoreStore
from database import record_custody_append, record_wal_capacity, sync_record_wait_cache
from routers import sync
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from tests.unit.test_record_wal_handoff import Bucket
from tests.unit.test_sync_poll_limit import poll_client, poll_lua, poll_redis  # noqa: F401
from utils.batch_pipeline import artifact_policy, intake, live_upload, record_lease_append
from utils.other import storage
from utils.sync import capture_manifest, wal_receipt_lookup

URL = '/v2/sync-local-files'
DEVICE = 'android_abcdef01'
# Recent audio: the probe hands files older than 71 hours to the upload (SCA-10562).
CLAIMS = [{'name': f'audio_fixture_{int(time.time()) - 60}.bin', 'sha256': 'a' * 64}]


@pytest.fixture
def retry(monkeypatch):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    return capture_manifest.issue_retry_handle('owner', DEVICE, 'target', CLAIMS)


@pytest.mark.parametrize('change', ['owner', 'device', 'target', 'name', 'bytes', 'extra', 'expired', 'signature'])
def test_handle_requires_exact_authenticated_identity_and_live_expiry(retry, monkeypatch, change):
    owner, device, target = 'owner', DEVICE, 'target'
    claims = [dict(CLAIMS[0])]
    if change == 'owner':
        owner = 'other'
    elif change == 'device':
        device = 'ios_abcdef01'
    elif change == 'target':
        target = 'other'
    elif change == 'name':
        claims[0]['name'] = 'renamed.bin'
    elif change == 'bytes':
        claims[0]['sha256'] = 'b' * 64
    elif change == 'extra':
        claims *= 2
    elif change == 'expired':
        monkeypatch.setattr(capture_manifest.time, 'time', lambda: int(retry.split('.')[0]))
    else:
        retry = retry[:-1] + ('a' if retry[-1] != 'a' else 'b')
    assert not capture_manifest.valid_retry_handle(retry, owner, device, target, claims)


def test_live_manifest_and_probe_recheck_state_independently(poll_client, monkeypatch, retry):
    payload = {'conversation_id': 'target', 'files': CLAIMS}
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01', 'X-Omi-Wal-Retry': retry}
    renewed = AsyncMock()
    monkeypatch.setattr(sync, '_renew_custody_lease', renewed)
    monkeypatch.setattr(sync, '_capture_matches_server_conversation', lambda *args: True)
    monkeypatch.setattr(sync, 'claim_conversation_manifest', lambda *args: True)
    monkeypatch.setattr(sync, 'record_product_event', lambda *args, **kwargs: None)
    monkeypatch.setattr(live_upload, 'cached_record_wait', lambda *args: 'record_jobs_missing')
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
    has_receipts = False
    monkeypatch.setattr(live_upload.record_wal_handoff.receipts, 'has_receipts', lambda *args: has_receipts)
    manifest = poll_client.post('/v2/sync-capture-manifest', json=payload, headers=headers)
    renewed.assert_awaited_once_with('owner', 'target')
    assert manifest.status_code == 200 and manifest.json()['manifest']
    assert manifest.headers['x-omi-wal-retry'] == 'check'
    wait = poll_client.put(URL, json=payload, headers=headers)
    assert wait.status_code == 503 and wait.json()['code'] == 'record_capture_pending'
    assert wait.headers['retry-after'].endswith(' GMT') and 'x-omi-wal-retry' not in wait.headers
    has_receipts = True
    assert poll_client.put(URL, json=payload, headers=headers).status_code == 204
    has_receipts = False
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: True)
    assert poll_client.put(URL, json=payload, headers=headers).status_code == 204
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
    monkeypatch.setattr(sync, 'memoized_record_wait', AsyncMock(side_effect=TimeoutError))
    assert poll_client.put(URL, json=payload, headers=headers).status_code == 204
    renewed.assert_awaited_once()
    monkeypatch.setattr(live_upload, 'cached_record_wait', lambda *args: None)
    miss = poll_client.post('/v2/sync-capture-manifest', json=payload, headers=headers)
    assert miss.status_code == 200 and 'x-omi-wal-retry' not in miss.headers


@pytest.fixture
def multipart_sync(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sync, 'memoized_record_wait', AsyncMock(return_value=None))
    monkeypatch.setattr(sync, 'get_sync_ledger_fence_mode', lambda: sync.SyncLedgerFenceMode.ACTIVE)
    monkeypatch.setattr(sync, '_capture_matches_server_conversation', lambda *a, **kw: True)
    monkeypatch.setattr(sync.legacy_dark, 'current_mode', lambda *_: sync.legacy_dark.LegacySyncMode.ON)
    monkeypatch.setattr(sync.legacy_dark, 'read_ledger_row', lambda _uid, _content_id: None)
    monkeypatch.setattr(sync, 'get_hard_restriction_status', lambda *_: (False, None))
    monkeypatch.setattr(sync, 'is_daily_audio_ceiling_exceeded', lambda *_: False)
    monkeypatch.setattr(sync, 'lever_enabled', lambda *_: True)
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', lambda *_, **__: SimpleNamespace(managed=True))
    monkeypatch.setattr(sync, 'retained_source_offsets', lambda *a, **kw: {})
    monkeypatch.setattr(sync, 'ramp_admission_policy', lambda uid, policy, **kw: policy)
    monkeypatch.setattr(live_upload, 'remember_record_wait', lambda *_: None)


@pytest.mark.parametrize(
    'case', ['exact', 'legacy', 'mixed_torn', 'stale_manifest', 'coverage', 'coverage_opt_in', 'empty', 'future']
)
def test_handle_only_after_exact_nonempty_verified_post(case, poll_client, monkeypatch, multipart_sync):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    stamp = int(time.time()) + (40 if case == 'future' else -10)
    name = f'audio_omi_{stamp}.bin'
    audio = b'\0\0\0\x01x' if case != 'empty' else b'\0\0'
    parts = [(name, audio)]
    if case == 'mixed_torn':
        parts.append((f'audio_omi_{stamp - 1}.bin', b'\0'))
    claims = [{'name': n, 'sha256': hashlib.sha256(data).hexdigest()} for n, data in parts]
    token = capture_manifest.issue_capture_manifest('owner', DEVICE, 'target', claims)
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01', 'X-Omi-Sync-Capture-Manifest': token}
    if case != 'legacy':
        headers['X-Omi-Wal-Retry'] = '1'
    if case == 'coverage_opt_in':
        headers['X-Omi-Wal-Coverage'] = '1'
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100')
    observed = []
    monkeypatch.setattr(sync, 'remember_recovery_waits', lambda *args: observed.append(args))
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_PRECHECK_PERCENT', '100')
    monkeypatch.setattr(sync, 'coverage_wait_remaining_seconds', lambda key: 900)
    if case == 'stale_manifest':
        parts[0] = (name, audio + b'y')

    async def decide(**kwargs):
        if case in {'coverage', 'coverage_opt_in'}:
            response = live_upload._coverage_pending('owner', 'target', 'a' * 64, 'b' * 64, (1, len(audio)), memo='hit')
            response.coverage_wait_conversation = 'target'
            return response
        return await live_upload.conversation_pending(
            live_upload.RecordUploadWait.RECORD_JOBS_MISSING, 'owner', 'target'
        )

    monkeypatch.setattr(sync, 'registered_record_response', decide)
    response = poll_client.post(
        URL + '?conversation_id=target', headers=headers, files=[('files', (n, data)) for n, data in parts]
    )
    assert response.status_code == {'empty': 200, 'stale_manifest': 422}.get(case, 503), response.text
    handle = response.headers.get('x-omi-wal-retry')
    if case == 'exact':
        assert capture_manifest.valid_retry_handle(handle, 'owner', DEVICE, 'target', claims)
    else:
        assert handle is None
    coverage = response.headers.get('x-omi-wal-coverage')
    if case == 'coverage_opt_in':
        assert coverage is not None
        assert capture_manifest.verify_coverage_ticket(coverage, 'owner', DEVICE, 'target', claims)[:2] == (
            'b' * 64,
            len(audio),
        )
        content_id = capture_manifest.sync_content_id_from_claims('owner', [(name, claims[0]['sha256'])])
        assert len(observed) == 1 and observed[0][:3] == (DEVICE, 'target', [content_id])
    else:
        assert coverage is None
        assert not observed


@pytest.mark.parametrize('case', ['ticket', 'disabled', 'legacy', 'expired', 'wrong_device', 'receipt', 'recovery'])
def test_batch_intake_discovered_owner_uses_same_coverage_protocol(case, poll_client, monkeypatch, multipart_sync):
    # Live admission is off. Only intake's authorized snapshot can find the registered owner.
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'off')
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    monkeypatch.delenv('SYNC_RECORD_COVERAGE_PRECHECK_PERCENT', raising=False)
    if case not in {'disabled', 'recovery'}:
        monkeypatch.setenv('SYNC_RECORD_COVERAGE_PRECHECK_PERCENT', '100')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100' if case == 'recovery' else '0')
    monkeypatch.setattr(sync, 'resolve_batch_policy', lambda _: BatchUnitPolicy(batch_enabled=True))
    archive = Mock(return_value=[])
    monkeypatch.setattr(sync, 'archive_mobile_batch_raw_files', archive)
    monkeypatch.setattr(sync.upload_entitlement, 'classify', lambda _: 'unknown')
    store = MemoryStore()
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda s: s)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(live_upload.record_wal_sample, 'observe', AsyncMock())
    monkeypatch.setattr(live_upload.record_wal_settle_shadow, 'observe', AsyncMock())
    monkeypatch.setattr(live_upload.record_wal_duplicate, 'select', lambda *_: ('off', None))
    target = {
        'source': 'omi',
        'client_device_id': 'other' if case == 'wrong_device' else DEVICE,
        'record_lane_owner': live_upload.OWNER,
    }

    def authorize(_store, seed, *, snapshots):
        assert seed.owner_id == 'owner' and seed.conversation_id == 'target'
        snapshots.update(user={}, conversations={'target': target})
        return object()

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    name, audio = f'audio_omi_{int(time.time()) - 10}.bin', b'\0\0\0\x01x'
    claims = [{'name': name, 'sha256': hashlib.sha256(audio).hexdigest()}]
    content = capture_manifest.sync_content_id_from_claims('owner', [(name, claims[0]['sha256'])])
    if case == 'receipt':
        store.rows['content', f'owner/{content}'] = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_existing'}
        store.rows['intakes', 'bp_existing'] = {
            'owner_id': 'owner',
            'content_id': content,
            'segment_ids': ['segment'],
            'total_files': 1,
            'lane': 'fresh',
        }
        store.rows['jobs', 'segment'] = {'state': 'ready'}
    answer = AsyncMock(
        return_value=live_upload._coverage_pending('owner', 'target', 'a' * 64, 'b' * 64, (1, len(audio)), memo='hit')
    )
    monkeypatch.setattr(live_upload, '_answer_registered_upload', answer)
    remaining = Mock(return_value=1 if case == 'expired' else 900)
    monkeypatch.setattr(sync, 'coverage_wait_remaining_seconds', remaining)
    observed = Mock()
    monkeypatch.setattr(sync, 'remember_recovery_waits', observed)
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01', 'X-Omi-Wal-Retry': '1'}
    if case != 'legacy':
        headers['X-Omi-Wal-Coverage'] = '1'
    counters = [sync.OMI_SYNC_COVERAGE_MULTIPART_WAITS_TOTAL.labels(protocol=p) for p in ('coverage_v1', 'legacy')]
    before = [counter._value.get() for counter in counters]
    response = poll_client.post(URL + '?conversation_id=target', headers=headers, files=[('files', (name, audio))])
    assert response.status_code == (202 if case == 'receipt' else 503), response.text
    if case == 'receipt':
        assert response.json()['job_id'] == 'bp_existing'
        assert response.json()['status'] == 'queued'
    assert ('retry-after' in response.headers) == (case != 'receipt')
    assert 'x-omi-wal-retry' not in response.headers
    ticket = response.headers.get('x-omi-wal-coverage')
    archive.assert_called_once()
    delta = [counter._value.get() - value for counter, value in zip(counters, before)]
    if case in {'wrong_device', 'receipt'}:
        assert delta == [0, 0] and ticket is None
        answer.assert_not_awaited()
    else:
        answer.assert_awaited_once()
        assert response.json()['code'] == 'record_capture_pending'
        assert delta == ([0, 1] if case == 'legacy' else [1, 0])
        if case == 'ticket':
            assert capture_manifest.verify_coverage_ticket(ticket, 'owner', DEVICE, 'target', claims)[:2] == (
                'b' * 64,
                len(audio),
            )
            monkeypatch.setattr(sync, 'cached_coverage_wait', lambda key: key == 'b' * 64)
            probe = poll_client.put(
                URL,
                headers={**headers, 'X-Omi-Wal-Coverage': ticket},
                json={'conversation_id': 'target', 'files': claims},
            )
            assert probe.status_code == 503 and probe.headers['x-omi-wal-coverage'] == 'wait'
        else:
            assert ticket == ('pending' if case in {'expired', 'recovery'} else None)
    if case in {'ticket', 'expired'}:
        remaining.assert_called_once_with('b' * 64)
    else:
        remaining.assert_not_called()
    if case == 'recovery':
        observed.assert_called_once()
        assert observed.call_args.args[:3] == (DEVICE, 'target', [content])
    else:
        observed.assert_not_called()


@pytest.mark.parametrize('change', [None, 'account', 'device', 'target', 'owner', 'key', 'name', 'digest', 'expired'])
def test_coverage_ticket_authenticates_exact_bundle_and_memo(monkeypatch, change):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    now = 1790000000
    monkeypatch.setattr(capture_manifest.time, 'time', lambda: now)
    uid, device, target = 'owner', DEVICE, 'target'
    claims = [*CLAIMS, {'name': 'other.bin', 'sha256': 'b' * 64}]
    content = capture_manifest.sync_content_id_from_claims(uid, ((c['name'], c['sha256']) for c in claims))
    ticket = capture_manifest.issue_coverage_ticket(uid, device, target, content, 'a' * 64, 'b' * 64, 437000, now + 900)
    claims = [dict(claim) for claim in reversed(claims)]
    if change == 'account':
        uid = 'foreign'
    elif change == 'device':
        device = 'ios_abcdef01'
    elif change == 'target':
        target = 'foreign'
    elif change in ('owner', 'key'):
        fields = ticket.split('.')
        fields[1 if change == 'owner' else 2] = 'c' * 64
        ticket = '.'.join(fields)
    elif change == 'name':
        claims[0]['name'] = 'renamed.bin'
    elif change == 'digest':
        claims[0]['sha256'] = 'c' * 64
    elif change == 'expired':
        monkeypatch.setattr(capture_manifest.time, 'time', lambda: now + 900)
    expected = ('b' * 64, 437000, now + 900) if change is None else None
    assert capture_manifest.verify_coverage_ticket(ticket, uid, device, target, claims) == expected


def test_coverage_put_reads_one_exact_memo_and_keeps_upload_metrics_separate(poll_client, monkeypatch):
    monkeypatch.delenv('SYNC_RECORD_COVERAGE_PRECHECK_PERCENT', raising=False)
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    key = 'b' * 64
    content = capture_manifest.sync_content_id_from_claims('owner', ((c['name'], c['sha256']) for c in CLAIMS))
    ticket = capture_manifest.issue_coverage_ticket(
        'owner', DEVICE, '-', content, 'a' * 64, key, 437000, int(time.time()) + 900
    )
    reads = []
    marker = True

    def lookup(candidate):
        reads.append(candidate)
        return marker

    monkeypatch.setattr(sync, 'cached_coverage_wait', lookup)
    conversation_lookup = AsyncMock()
    monkeypatch.setattr(sync, 'memoized_record_wait', conversation_lookup)
    payload = {'conversation_id': '-', 'files': CLAIMS}
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01', 'X-Omi-Wal-Coverage': ticket}
    before = sync.OMI_SYNC_COVERAGE_PRECHECK_AVOIDED_AUDIO_BYTES_TOTAL._value.get()
    assert poll_client.put(URL, headers=headers, json=payload).status_code == 204
    assert reads == []
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_PRECHECK_PERCENT', '100')
    response = poll_client.put(URL, headers=headers, json=payload)
    assert response.status_code == 503
    assert response.json()['code'] == 'record_capture_pending'
    assert 0 < response.json()['retry_after_seconds'] <= 900
    assert int(response.headers['retry-after']) == response.json()['retry_after_seconds']
    assert response.headers['x-omi-wal-coverage'] == 'wait'
    assert reads == [key]
    assert sync.OMI_SYNC_COVERAGE_PRECHECK_AVOIDED_AUDIO_BYTES_TOTAL._value.get() == before + 437000
    marker = False
    assert poll_client.put(URL, headers=headers, json=payload).status_code == 204
    assert reads == [key, key]
    assert poll_client.put(URL, headers=headers, json={**payload, 'conversation_id': 'other'}).status_code == 204
    assert reads == [key, key]
    conversation_lookup.assert_not_awaited()


def test_recovery_prepare_defaults_off_and_only_permits_one_exact_file(poll_client, monkeypatch):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    monkeypatch.delenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', raising=False)
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01', capture_manifest.RECOVERY_HEADER: 'prepare'}
    payload = {'conversation_id': 'target', 'files': CLAIMS}
    assert capture_manifest.RECOVERY_HEADER not in poll_client.put(URL, headers=headers, json=payload).headers
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100')
    now = 1790000000 + 3600
    monkeypatch.setattr(capture_manifest.time, 'time', lambda: now)
    content = capture_manifest.sync_content_id_from_claims('owner', ((c['name'], c['sha256']) for c in CLAIMS))
    first_seen = None

    def first_wait(device, target, content_id):
        return first_seen if (device, target, content_id) == (DEVICE, 'target', content) else None

    monkeypatch.setattr(wal_receipt_lookup, 'first_recovery_wait', first_wait)
    assert capture_manifest.RECOVERY_HEADER not in poll_client.put(URL, headers=headers, json=payload).headers
    first_seen = now
    assert capture_manifest.RECOVERY_HEADER not in poll_client.put(URL, headers=headers, json=payload).headers
    now += 86400
    response = poll_client.put(URL, headers=headers, json=payload)
    assert response.status_code == 204
    handle = response.headers[capture_manifest.RECOVERY_HEADER]
    assert (
        capture_manifest.RECOVERY_HEADER
        not in poll_client.put(URL, headers=headers, json={**payload, 'conversation_id': 'other'}).headers
    )
    assert capture_manifest.verify_coverage_recovery_handle(handle, 'owner', DEVICE, 'target', content)
    assert not capture_manifest.verify_coverage_recovery_handle(handle, 'owner', DEVICE, 'target', 'b' * 64)
    assert not capture_manifest.verify_coverage_recovery_handle(handle, 'owner', 'ios_abcdef01', 'target', content)
    assert not capture_manifest.verify_coverage_recovery_handle(handle, 'other', DEVICE, 'target', content)
    assert not capture_manifest.verify_coverage_recovery_handle(handle, 'owner', DEVICE, 'other', content)
    assert (
        capture_manifest.RECOVERY_HEADER
        not in poll_client.put(URL, headers=headers, json={**payload, 'files': CLAIMS * 2}).headers
    )


def test_recovery_grant_refuses_replay_on_a_different_session(poll_client, monkeypatch, multipart_sync):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'off')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    owner = ('users', 'owner')
    row = {
        'record_lane_owner': live_upload.OWNER,
        'source': 'omi',
        'client_device_id': DEVICE,
        'private_cloud_sync_enabled': True,
        'record_audio_closed': True,
    }
    from config.record_audio import record_identity

    intake_a = 'bp_' + record_identity('owner', 'target-a')[0]
    intake_b = 'bp_' + record_identity('owner', 'target-b')[0]
    firestore = StrictFirestore(
        {
            owner: {'private_cloud_sync_enabled': True},
            (*owner, 'recording_sessions', 'session-a'): {'conversation_id': 'target-a'},
            (*owner, 'recording_sessions', 'session-b'): {'conversation_id': 'target-b'},
            (*owner, 'conversations', 'target-a'): row,
            (*owner, 'conversations', 'target-b'): row,
            ('batch_pipeline_dev_intakes', intake_a): {'segment_ids': ['seg-a']},
            ('batch_pipeline_dev_intakes', intake_b): {'segment_ids': ['seg-b']},
            ('batch_pipeline_dev_jobs', 'seg-a'): {'state': 'committed'},
            ('batch_pipeline_dev_jobs', 'seg-b'): {'state': 'committed'},
        }
    )
    store = FirestoreStore('batch_pipeline_dev', firestore_client=firestore)
    monkeypatch.setattr(record_custody_append, 'get_firestore_client', lambda: firestore)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    policy = SimpleNamespace(live_admission_enabled=True, live_record_enabled=True)
    monkeypatch.setattr(sync, 'resolve_batch_policy', lambda _: policy)

    async def uncovered(*args, **kwargs):
        return live_upload._pending(live_upload.RecordUploadWait.AUDIO_COVERAGE_UNPROVEN)

    monkeypatch.setattr(live_upload, '_answer_registered_upload', uncovered)
    monkeypatch.setattr(live_upload.record_wal_sample, 'observe', AsyncMock())
    handoff = AsyncMock(return_value=None)
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff', handoff)

    observed = {}

    def remember_waits(device, target, content_ids, observed_at):
        for content_id in content_ids:
            observed.setdefault((device, target, content_id), observed_at)

    monkeypatch.setattr(sync, 'remember_recovery_waits', remember_waits)
    monkeypatch.setattr(wal_receipt_lookup, 'first_recovery_wait', lambda *args: observed.get(args))

    name = f'audio_omi_{int(time.time()) - 10}.bin'
    audio = b'\0\0\0\x01x'
    claim = {'name': name, 'sha256': hashlib.sha256(audio).hexdigest()}
    content = capture_manifest.sync_content_id_from_claims('owner', [(name, claim['sha256'])])
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01', 'X-Omi-Wal-Coverage': '1'}
    recovery_header = capture_manifest.RECOVERY_HEADER
    prepare_headers = {**headers, recovery_header: 'prepare'}
    payload = {'conversation_id': '-', 'files': [claim]}
    files = [('files', (name, audio))]
    session_a = URL + '?recording_session_id=session-a'
    session_b = URL + '?recording_session_id=session-b'

    wait = poll_client.post(session_a, headers=headers, files=files)
    assert wait.status_code == 503, wait.text
    evidence_key = (DEVICE, 'target-a', content)
    assert set(observed) == {evidence_key}
    observed[evidence_key] -= 86400
    for url in (URL, URL + '?recording_session_id=unknown', session_b):
        response = poll_client.put(url, headers=prepare_headers, json=payload)
        assert response.status_code == 204 and recovery_header not in response.headers
    response = poll_client.put(session_a, headers=prepare_headers, json=payload)
    assert response.status_code == 204
    grant = response.headers[recovery_header]
    replay_headers = {**headers, recovery_header: grant}

    replay = poll_client.post(session_b, headers=replay_headers, files=files)
    assert replay.status_code == 503 and replay.json()['code'] == 'record_capture_pending'
    assert recovery_header not in replay.headers
    handoff.assert_not_awaited()

    assert poll_client.post(session_a, headers=replay_headers, files=files).status_code == 503
    handoff.assert_awaited_once()
    assert handoff.await_args.kwargs['cid'] == 'target-a'


def test_recovery_header_cannot_bypass_conversation_memo(poll_client, monkeypatch):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100')
    wait = live_upload._pending(live_upload.RecordUploadWait.AUDIO_COVERAGE_UNPROVEN)
    early_lookup = AsyncMock(return_value=wait)
    monkeypatch.setattr(sync, 'memoized_record_wait', early_lookup)
    monkeypatch.setattr(sync, 'get_sync_ledger_fence_mode', lambda: pytest.fail('upload escaped the early wait'))
    stamp = int(time.time()) - 10
    response = poll_client.post(
        URL + '?conversation_id=target',
        headers={capture_manifest.RECOVERY_HEADER: f'{int(time.time()) + 60}.' + 'a' * 64},
        files=[('files', (f'audio_omi_{stamp}.bin', b'\0\0\0\x01x'))],
    )
    assert response.status_code == 503
    early_lookup.assert_awaited_once_with('owner', 'target')


def test_coverage_tickets_are_invalidated_when_packet_enforcement_changes(monkeypatch):
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    monkeypatch.setattr(capture_manifest, 'packet_diff_mode', lambda _: 'shadow')
    uid = 'owner'
    content = capture_manifest.sync_content_id_from_claims(uid, ((c['name'], c['sha256']) for c in CLAIMS))
    expires = int(time.time()) + 900
    fields = (uid, DEVICE, 'target', content, 'a' * 64, 'b' * 64, 437000, expires)
    shadow = capture_manifest.issue_coverage_ticket(*fields)
    monkeypatch.setattr(capture_manifest, 'packet_diff_mode', lambda _: 'enforce')
    assert capture_manifest.verify_coverage_ticket(shadow, uid, DEVICE, 'target', CLAIMS) is None
    enforce = capture_manifest.issue_coverage_ticket(*fields)
    assert capture_manifest.verify_coverage_ticket(enforce, uid, DEVICE, 'target', CLAIMS) == (
        'b' * 64,
        437000,
        expires,
    )
    monkeypatch.setattr(capture_manifest, 'packet_diff_mode', lambda _: 'off')
    assert capture_manifest.verify_coverage_ticket(enforce, uid, DEVICE, 'target', CLAIMS) is None


CANARY = 'SYNC_RECORD_COVERAGE_RECOVERY_OWNER_KEYS'
OWNER_KEY = hashlib.sha256(b'owner').hexdigest()


@pytest.fixture
def expired_wal(poll_redis, monkeypatch, multipart_sync, request):
    stamp = int(time.time()) - 7200
    monkeypatch.setenv(CANARY, OWNER_KEY)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_PRECHECK_PERCENT', '0')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'off')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: poll_redis)
    monkeypatch.setattr(
        sync,
        'resolve_batch_policy',
        lambda _: BatchUnitPolicy(batch_enabled=True, live_record_enabled=True, live_admission_enabled=True),
    )
    monkeypatch.setattr(sync, 'archive_mobile_batch_raw_files', Mock(return_value=[]))
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'rearm_partial', AsyncMock())
    monkeypatch.setattr(live_upload.record_wal_sample, 'observe', AsyncMock())
    monkeypatch.setattr(live_upload.record_wal_settle_shadow, 'observe', AsyncMock())
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(artifact_policy, 'artifacts_for', lambda _: object())
    bucket = Bucket()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda _: bucket))
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *_: False)
    miss = Mock(wraps=live_upload._covered)
    monkeypatch.setattr(live_upload, '_covered', miss)
    handoff = AsyncMock(wraps=live_upload.record_wal_handoff.handoff)
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff', handoff)
    record, segment = live_upload.record_identity('owner', 'target')
    row = dict(
        record_lane_owner=live_upload.OWNER,
        source='omi',
        client_device_id=DEVICE,
        private_cloud_sync_enabled=True,
        record_audio_closed=True,
        status='completed',
    )
    firestore = StrictFirestore(
        {
            ('users', 'owner'): {'private_cloud_sync_enabled': True},
            ('users', 'owner', 'conversations', 'target'): row,
            ('users', 'owner', 'sync_content_ledger_dev', record): dict(
                job_id='bp_' + record,
                dispatch_protocol='batch_v1',
                status='completed',
                result=dict(
                    new_memories=['target'], updated_memories=[], total_segments=1, failed_segments=0, errors=[]
                ),
            ),
            ('batch_pipeline_dev_intakes', 'bp_' + record): dict(
                owner_id='owner',
                conversation_id='target',
                content_id=record,
                segment_ids=[segment],
                total_files=1,
                lane='fresh',
            ),
            ('batch_pipeline_dev_jobs', segment): dict(
                owner_id='owner',
                conversation_id='target',
                privacy_generation=0,
                state='committed',
                segment_id=segment,
                capture_at=stamp - 60,
                audio_uri='synthetic://record',
                duration_seconds=1,
                priority=1,
            ),
        }
    )
    store = FirestoreStore('batch_pipeline_dev', firestore_client=firestore)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    name = f'audio_omi_pcm16_16000_1_fs160_{stamp}.bin'
    sample = getattr(request, 'param', 0)
    audio = ((320).to_bytes(4, 'little') + sample.to_bytes(2, 'little') * 160) * 20
    claim = {'name': name, 'sha256': hashlib.sha256(audio).hexdigest()}
    files = [('files', (name, audio))]
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01', 'X-Omi-Wal-Coverage': '1'}
    return SimpleNamespace(
        url=URL + '?conversation_id=target',
        headers=headers,
        files=files,
        claim=claim,
        handoff=handoff,
        miss=miss,
        bucket=bucket,
        firestore=firestore,
        rows=firestore.rows,
        record=record,
        segment=segment,
        stamp=stamp,
    )


@pytest.mark.parametrize('expired_wal,expected', [(0, 200), (8192, 409)], indirect=['expired_wal'])
def test_expired_coverage_wait_reaches_signed_recovery(poll_client, poll_redis, expired_wal, expected):
    wal = expired_wal
    url, headers, files = wal.url, wal.headers, wal.files
    for _ in range(2):
        wait = poll_client.post(url, headers=headers, files=files)
        assert wait.status_code == 503, wait.text
        assert wait.headers['X-Omi-Wal-Coverage'] == 'pending'
    wal.miss.assert_called_once()
    wal.handoff.assert_not_awaited()

    prepare = {**headers, capture_manifest.RECOVERY_HEADER: 'prepare'}
    payload = {'conversation_id': 'target', 'files': [wal.claim]}
    assert capture_manifest.RECOVERY_HEADER not in poll_client.put(URL, headers=prepare, json=payload).headers
    (key,) = poll_redis.keys('sync:record_recovery_wait:*')
    poll_redis.decrby(key, 86400)
    grant = poll_client.put(URL, headers=prepare, json=payload).headers[capture_manifest.RECOVERY_HEADER]
    assert poll_client.post(url, headers=headers, files=files).status_code == 503
    wal.handoff.assert_not_awaited()
    assert not wal.bucket.rows
    replay = poll_client.post(url, headers={**headers, capture_manifest.RECOVERY_HEADER: grant}, files=files)
    assert replay.status_code == expected, replay.text
    assert len(wal.bucket.rows) == 1
    wal.handoff.assert_awaited_once()
    assert wal.handoff.await_args.kwargs['admit_recovery']
    if expected == 409:
        # This marker really does own the exact held copy. No second admission.
        assert poll_client.post(url, headers=headers, files=files).status_code == 409
        assert (
            poll_client.post(url, headers={**headers, capture_manifest.RECOVERY_HEADER: grant}, files=files).status_code
            == 409
        )
        assert wal.bucket.attempts == 1
        assert sum(bool(call.kwargs.get('admit_recovery')) for call in wal.handoff.await_args_list) == 1


@pytest.mark.parametrize(
    'case',
    [
        'legacy',
        'disabled',
        'settle_off',
        'open',
        'pending',
        'wrong_owner',
        'generation',
        'retained',
        'donor',
        'conflicting_receipt',
        'go',
        'go_record',
        'position',
        'invalid_header',
        'day_31',
        'not_selected',
        'invalid_list',
        'too_many',
        'empty',
        'duplicate',
        'privacy',
        'unstructured',
    ],
)
def test_expired_coverage_wait_requires_actionable_recovery(case, poll_client, poll_redis, expired_wal, monkeypatch):
    wal = expired_wal
    row = wal.rows['users', 'owner', 'conversations', 'target']
    job = wal.rows['batch_pipeline_dev_jobs', wal.segment]
    if case == 'legacy':
        del wal.headers['X-Omi-Wal-Coverage']
    elif case == 'disabled':
        monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '0')
    elif case == 'settle_off':
        monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'false')
    elif case == 'open':
        row['record_audio_closed'] = False
    elif case == 'pending':
        job['state'] = 'queued'
    elif case == 'wrong_owner':
        job['owner_id'] = 'another'
    elif case == 'generation':
        job['privacy_generation'] = 1
    elif case == 'retained':
        row[RETAINED_DONORS_FIELD] = ['donor']
    elif case == 'donor':
        row[live_upload.MERGE_TARGET_FIELD] = 'successor'
    elif case == 'conflicting_receipt':
        row['record_wal_handoff_present'] = True
        wal.handoff.side_effect = live_upload.record_wal_handoff.receipts.HandoffConflict('conflict')
    elif case == 'go':
        wal.rows['batch_pipeline_dev_owners', live_upload.privacy_owner_key('owner')] = dict(
            batch_engine='go', batch_engine_epoch=1
        )
    elif case == 'go_record':
        wal.rows['users', 'owner', 'sync_content_ledger_dev', wal.record]['engine'] = 'go'
    elif case == 'position':
        monkeypatch.setattr(live_upload, '_envelope_settlement_allowed', lambda *_: False)
    elif case == 'invalid_header':
        wal.headers[capture_manifest.RECOVERY_HEADER] = 'malformed'
    elif case == 'day_31':
        monkeypatch.setattr(live_upload, 'time', lambda: time.time() + 31 * 86400)
    elif case == 'not_selected':
        monkeypatch.setenv(CANARY, 'a' * 64)
    elif case == 'invalid_list':
        monkeypatch.setenv(CANARY, OWNER_KEY + ',*')
    elif case == 'too_many':
        monkeypatch.setenv(CANARY, ','.join([OWNER_KEY, *(f'{i:064x}' for i in range(20))]))
    elif case == 'empty':
        monkeypatch.delenv(CANARY)
    elif case == 'duplicate':
        monkeypatch.setenv(CANARY, f'{OWNER_KEY},{OWNER_KEY}')
    elif case == 'privacy':
        row['private_cloud_sync_enabled'] = False
    elif case == 'unstructured':
        wal.files = [('files', (f'audio_omi_pcm16_16000_{int(time.time()) - 7200}.bin', wal.files[0][1][1]))]
    response = poll_client.post(wal.url, headers=wal.headers, files=wal.files)
    assert response.status_code == 409, response.text
    assert 'X-Omi-Wal-Coverage' not in response.headers
    assert not poll_redis.keys('sync:record_recovery_wait:*')
    if case == 'conflicting_receipt':
        assert not wal.handoff.await_args.kwargs.get('admit_recovery')
    else:
        wal.handoff.assert_not_awaited()


def test_rebundling_cannot_extend_the_first_wait(poll_client, poll_redis, expired_wal):
    wal = expired_wal
    assert poll_client.post(wal.url, headers=wal.headers, files=wal.files).status_code == 503
    (key,) = poll_redis.keys('sync:record_recovery_wait:*')
    first = poll_redis.decrby(key, 3600)
    sibling = ('files', (f'audio_omi_pcm16_16000_1_fs160_{int(time.time()) - 7100}.bin', wal.files[0][1][1]))
    bundle = [sibling, *wal.files]
    assert poll_client.post(wal.url, headers=wal.headers, files=bundle).status_code == 503
    assert int(poll_redis.get(key)) == first
    assert len(poll_redis.keys('sync:record_recovery_wait:*')) == 2
    poll_redis.decrby(key, 4 * 86400)
    assert poll_client.post(wal.url, headers=wal.headers, files=bundle).status_code == 409
    wal.handoff.assert_not_awaited()


def _prepare(client, wal, claim):
    response = client.put(
        URL,
        headers={**wal.headers, capture_manifest.RECOVERY_HEADER: 'prepare'},
        json={'conversation_id': 'target', 'files': [claim]},
    )
    assert response.status_code == 204
    return response.headers.get(capture_manifest.RECOVERY_HEADER)


def _paced(response):
    assert response.status_code == 503, response.text
    assert response.headers['retry-after'].endswith(' GMT')
    assert response.json()['code'] == 'record_capture_pending'
    assert response.json()['retry_after_seconds'] > 0


def _wait(response):
    _paced(response)
    assert response.headers['X-Omi-Wal-Coverage'] == 'pending'


def _exhausted_transaction(*args, **kwargs):
    raise ValueError('Failed to commit transaction in 5 attempts.') from Aborted('contention')


@pytest.mark.parametrize('failure', [None, 'begin', 'commit', 'read_status', 'owner', 'global'])
def test_two_expired_grants_settle_independently(failure, poll_client, poll_redis, expired_wal, monkeypatch):
    wal = expired_wal
    monkeypatch.setenv(CANARY, ','.join([OWNER_KEY, *(f'{i:064x}' for i in range(19))]))
    dispatch = AsyncMock(side_effect=AssertionError('duplicate batch admission'))
    monkeypatch.setattr(sync, 'accept_batch_upload', dispatch)
    usage = Mock(side_effect=AssertionError('WAL recovery charged usage'))
    for meter in ('record_speech_ms', 'record_dg_usage_ms', 'reserve_backfill_speech'):
        monkeypatch.setattr(sync, meter, usage)
    name = f'audio_omi_pcm16_16000_1_fs160_{int(time.time()) - 7100}.bin'
    sibling = [('files', (name, wal.files[0][1][1]))]
    for files in (wal.files, sibling):
        _wait(poll_client.post(wal.url, headers=wal.headers, files=files))
    keys = poll_redis.keys('sync:record_recovery_wait:*')
    assert len(keys) == 2
    for key in keys:
        poll_redis.decrby(key, 86400)
    first, second = [_prepare(poll_client, wal, claim) for claim in (wal.claim, dict(wal.claim, name=name))]
    assert first and second and first != second

    def send(files, grant):
        return poll_client.post(wal.url, headers={**wal.headers, capture_manifest.RECOVERY_HEADER: grant}, files=files)

    wal.bucket.after_upload = Mock()
    assert send(wal.files, first).status_code == 200
    original = deepcopy(wal.bucket.rows)
    assert len(original) == 1
    assert wal.rows['users', 'owner', 'conversations', 'target']['record_wal_handoff_present']
    _wait(poll_client.post(wal.url, headers=wal.headers, files=sibling))
    assert send(sibling, first).status_code == 409
    assert wal.bucket.rows == original
    if failure:
        with monkeypatch.context() as outage:
            if failure in ('owner', 'global'):
                outage.setenv(f'RECORD_WAL_PENDING_{failure.upper()}_FILES', '0')
            else:
                outage.setattr(live_upload.record_wal_handoff.receipts, failure, _exhausted_transaction)
            retry = send(sibling, second)
            if failure == 'read_status':
                _paced(retry)  # The exact receipt lookup failed before any coverage decision.
            else:
                _wait(retry)
        assert record_wal_capacity.sample(wal.firestore)['files'] == int(failure == 'commit')
        assert len(wal.bucket.rows) == 1 + int(failure == 'commit')
        assert original.items() <= wal.bucket.rows.items()
        original = deepcopy(wal.bucket.rows)
    assert send(sibling, second).status_code == 200
    settled = deepcopy(wal.rows)
    monkeypatch.delenv(CANARY)
    assert send(sibling, second).status_code == send(wal.files, first).status_code == 200
    assert wal.rows == settled
    # After a failed commit the create-only retry verifies the existing generation.
    assert wal.bucket.attempts == 2 + int(failure == 'commit')
    assert wal.bucket.after_upload.call_count == len(wal.bucket.rows) == 2
    assert original.items() <= wal.bucket.rows.items()
    assert wal.rows['users', 'owner', 'conversations', 'target']['record_upload_revision'] == 2
    obligations = [row['obligation'] for row in wal.rows.values() if 'obligation' in row]
    assert len(obligations) == 2 and all(work['state'] == 'settled' for work in obligations)
    assert record_wal_capacity.sample(wal.firestore) == {'bytes': 0, 'files': 0}
    assert [key for key in wal.rows if key[0] == 'batch_pipeline_dev_jobs'] == [
        ('batch_pipeline_dev_jobs', wal.segment)
    ]
    dispatch.assert_not_awaited()
    usage.assert_not_called()


def test_lost_wait_and_prepare_still_allow_daily_recovery(poll_client, poll_redis, expired_wal, monkeypatch):
    wal = expired_wal

    def post():
        return poll_client.post(wal.url, headers=wal.headers, files=wal.files)

    _wait(post())  # The phone never sees the first 503.
    (key,) = poll_redis.keys('sync:record_recovery_wait:*')
    poll_redis.decrby(key, 86400)
    _wait(post())
    assert _prepare(poll_client, wal, wal.claim)  # Response lost after the phone checkpointed.
    poll_redis.decrby(key, 86400)
    with monkeypatch.context() as outage:
        outage.setattr(sync_record_wait_cache, '_marker_client', Mock(side_effect=TimeoutError))
        assert _prepare(poll_client, wal, wal.claim) is None
        _wait(post())
    poll_redis.decrby(key, 86400)
    _wait(post())
    wal.handoff.assert_not_awaited()
    grant = _prepare(poll_client, wal, wal.claim)
    assert grant
    response = poll_client.post(
        wal.url, headers={**wal.headers, capture_manifest.RECOVERY_HEADER: grant}, files=wal.files
    )
    assert response.status_code == 200


def _due_grant(poll_client, poll_redis, wal):
    _wait(poll_client.post(wal.url, headers=wal.headers, files=wal.files))
    (key,) = poll_redis.keys('sync:record_recovery_wait:*')
    poll_redis.decrby(key, 86400)
    grant = _prepare(poll_client, wal, wal.claim)
    assert grant
    return grant


@pytest.mark.parametrize('oldest', ['wal', 'unit'])
@pytest.mark.parametrize('signed', [False, True])
@pytest.mark.parametrize('sibling', [False, True])
def test_canary_admission_stops_at_oldest_capture_day_29(
    oldest, signed, sibling, poll_client, poll_redis, expired_wal, monkeypatch
):
    wal = expired_wal
    grant = _due_grant(poll_client, poll_redis, wal)
    if sibling:
        wal.rows['users', 'owner', 'conversations', 'target']['record_wal_handoff_present'] = True
    job = wal.rows['batch_pipeline_dev_jobs', wal.segment]
    stamp = wal.stamp
    job['capture_at'] = stamp + 60
    if oldest == 'unit':
        earlier = wal.segment + '_earlier'
        wal.rows['batch_pipeline_dev_jobs', earlier] = dict(job, segment_id=earlier, capture_at=stamp - 60)
        wal.rows['batch_pipeline_dev_intakes', 'bp_' + wal.record]['segment_ids'].append(earlier)
        wal.rows['users', 'owner', 'sync_content_ledger_dev', wal.record]['result']['total_segments'] = 2
        stamp -= 60
    cutoff = stamp + 29 * 86400
    (key,) = poll_redis.keys('sync:record_recovery_wait:*')
    poll_redis.set(key, cutoff - 86400)  # A recent first wait makes capture age the binding limit.
    monkeypatch.setattr(live_upload, 'time', lambda: cutoff - 1)
    _wait(poll_client.post(wal.url, headers=wal.headers, files=wal.files))
    monkeypatch.setattr(live_upload, 'time', lambda: cutoff)
    headers = {**wal.headers, capture_manifest.RECOVERY_HEADER: grant} if signed else wal.headers
    response = poll_client.post(wal.url, headers=headers, files=wal.files)
    assert response.status_code == 409, response.text
    assert not any(call.kwargs.get('admit_recovery') for call in wal.handoff.await_args_list)
    assert not wal.bucket.rows
    assert record_wal_capacity.sample(wal.firestore)['files'] == 0


@pytest.mark.parametrize('listed', [False, True])
@pytest.mark.parametrize('case', ['five_units', 'coalesced', 'unfinished_ledger', 'elapsed_grace'])
def test_first_file_grant_survives_extension_exclusions(
    case, listed, poll_client, poll_redis, expired_wal, monkeypatch
):
    wal = expired_wal
    _due_grant(poll_client, poll_redis, wal)
    if not listed:
        monkeypatch.delenv(CANARY)
    intake_row = wal.rows['batch_pipeline_dev_intakes', 'bp_' + wal.record]
    ledger = wal.rows['users', 'owner', 'sync_content_ledger_dev', wal.record]
    if case == 'five_units':
        job = wal.rows['batch_pipeline_dev_jobs', wal.segment]
        for i in range(1, 5):
            sid = f'{wal.segment}_{i}'
            wal.rows['batch_pipeline_dev_jobs', sid] = dict(job, segment_id=sid, capture_at=wal.stamp + i * 60)
            intake_row['segment_ids'].append(sid)
        ledger['result']['total_segments'] = 5
    elif case == 'coalesced':
        intake_row['coalesce_group'] = 'group'
    elif case == 'unfinished_ledger':
        ledger['status'] = 'processing'
    else:
        (key,) = poll_redis.keys('sync:record_recovery_wait:*')
        poll_redis.decrby(key, 4 * 86400)
    assert poll_client.post(wal.url, headers=wal.headers, files=wal.files).status_code == 409
    grant = _prepare(poll_client, wal, wal.claim)
    assert grant
    headers = {**wal.headers, capture_manifest.RECOVERY_HEADER: grant}
    assert poll_client.post(wal.url, headers=headers, files=wal.files).status_code == 200
    assert wal.bucket.attempts == 1
    assert record_wal_capacity.sample(wal.firestore)['files'] == 0


@pytest.mark.parametrize('sibling', [False, True])
def test_signed_transient_after_unsigned_grace_keeps_retry(sibling, poll_client, poll_redis, expired_wal):
    wal = expired_wal
    _due_grant(poll_client, poll_redis, wal)
    (key,) = poll_redis.keys('sync:record_recovery_wait:*')
    poll_redis.decrby(key, 4 * 86400)
    if sibling:
        wal.rows['users', 'owner', 'conversations', 'target']['record_wal_handoff_present'] = True
    grant = _prepare(poll_client, wal, wal.claim)
    assert grant
    headers = {**wal.headers, capture_manifest.RECOVERY_HEADER: grant}
    wal.bucket.fail_at = 1
    _wait(poll_client.post(wal.url, headers=headers, files=wal.files))
    assert not wal.bucket.rows
    assert poll_client.post(wal.url, headers=headers, files=wal.files).status_code == 200
    assert len(wal.bucket.rows) == 1
    assert record_wal_capacity.sample(wal.firestore)['files'] == 0


def test_exact_receipt_survives_canary_capture_cutoff(poll_client, poll_redis, expired_wal, monkeypatch):
    wal = expired_wal
    grant = _due_grant(poll_client, poll_redis, wal)
    headers = {**wal.headers, capture_manifest.RECOVERY_HEADER: grant}
    assert poll_client.post(wal.url, headers=headers, files=wal.files).status_code == 200
    settled = deepcopy(wal.rows)
    monkeypatch.setattr(live_upload, 'time', lambda: time.time() + 30 * 86400)
    for replay in (wal.headers, headers):
        assert poll_client.post(wal.url, headers=replay, files=wal.files).status_code == 200
    assert wal.rows == settled
    assert wal.bucket.attempts == 1


def test_signed_storage_failure_retries_without_duplicate_custody(poll_client, poll_redis, expired_wal, monkeypatch):
    wal = expired_wal
    grant = _due_grant(poll_client, poll_redis, wal)
    headers = {**wal.headers, capture_manifest.RECOVERY_HEADER: grant}
    wal.bucket.fail_at = 1
    _wait(poll_client.post(wal.url, headers=headers, files=wal.files))
    assert not wal.bucket.rows
    assert record_wal_capacity.sample(wal.firestore)['files'] == 1
    monkeypatch.delenv(CANARY)  # A valid existing grant survives rollback.
    assert poll_client.post(wal.url, headers=headers, files=wal.files).status_code == 200
    assert len(wal.bucket.rows) == 1
    assert record_wal_capacity.sample(wal.firestore)['files'] == 0


@pytest.mark.parametrize('case', ['wrong_owner', 'generation', 'retained', 'device', 'privacy', 'sibling_off', 'prior'])
def test_signed_sibling_rechecks_authority(case, poll_client, poll_redis, expired_wal, monkeypatch):
    wal = expired_wal
    grant = _due_grant(poll_client, poll_redis, wal)
    row = wal.rows['users', 'owner', 'conversations', 'target']
    row['record_wal_handoff_present'] = True
    job = wal.rows['batch_pipeline_dev_jobs', wal.segment]
    if case == 'wrong_owner':
        job['owner_id'] = 'other'
    elif case == 'generation':
        job['privacy_generation'] = 1
    elif case == 'retained':
        row[RETAINED_DONORS_FIELD] = ['donor']
    elif case == 'device':
        row['client_device_id'] = 'other'
    elif case == 'privacy':
        row['private_cloud_sync_enabled'] = False
    elif case == 'sibling_off':
        monkeypatch.delenv(CANARY)
    elif case == 'prior':
        content = capture_manifest.sync_content_id_from_claims('owner', [(wal.claim['name'], wal.claim['sha256'])])
        wal.rows['users', 'owner', 'sync_content_ledger_dev', content] = {'job_id': 'other'}
    response = poll_client.post(
        wal.url, headers={**wal.headers, capture_manifest.RECOVERY_HEADER: grant}, files=wal.files
    )
    assert response.status_code == 409, response.text
    assert not any(call.kwargs.get('admit_recovery') for call in wal.handoff.await_args_list)
    assert not wal.bucket.rows


@pytest.mark.parametrize(
    'failure',
    [
        ValueError,
        live_upload.record_wal_handoff.receipts.HandoffConflict,
        live_upload.BatchPrivacyBlocked,
    ],
)
def test_signed_conflict_does_not_use_grace(failure, poll_client, poll_redis, expired_wal):
    wal = expired_wal
    grant = _due_grant(poll_client, poll_redis, wal)
    wal.handoff.side_effect = failure('conflict')
    response = poll_client.post(
        wal.url, headers={**wal.headers, capture_manifest.RECOVERY_HEADER: grant}, files=wal.files
    )
    assert response.status_code == 409, response.text
    assert not wal.bucket.rows


def test_redis_loss_never_grants_or_extends_past_capture_cap(poll_client, expired_wal, monkeypatch):
    wal = expired_wal
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', Mock(side_effect=TimeoutError))
    for days in (28, 29, 30, 31):
        monkeypatch.setattr(live_upload, 'time', lambda: time.time() + days * 86400)
        response = poll_client.post(wal.url, headers=wal.headers, files=wal.files)
        if days >= 29:
            assert response.status_code == 409
        else:
            _wait(response)
        assert _prepare(poll_client, wal, wal.claim) is None
    wal.handoff.assert_not_awaited()


@pytest.mark.parametrize('failure', ['check', 'settle'])
def test_signed_transient_after_commit_replays_exact_receipt(
    failure, poll_client, poll_redis, expired_wal, monkeypatch
):
    wal = expired_wal
    grant = _due_grant(poll_client, poll_redis, wal)
    headers = {**wal.headers, capture_manifest.RECOVERY_HEADER: grant}
    with monkeypatch.context() as outage:
        if failure == 'check':
            outage.setattr(live_upload.record_wal_handoff, 'coverage', AsyncMock(return_value=('check_failed', 0.0)))
        else:
            outage.setattr(live_upload.record_wal_handoff.receipts, 'settle', Mock(side_effect=TimeoutError))
        _wait(poll_client.post(wal.url, headers=headers, files=wal.files))
    assert record_wal_capacity.sample(wal.firestore)['files'] == 1
    assert poll_client.post(wal.url, headers=wal.headers, files=wal.files).status_code == 200
    assert wal.bucket.attempts == 1
    assert record_wal_capacity.sample(wal.firestore)['files'] == 0
