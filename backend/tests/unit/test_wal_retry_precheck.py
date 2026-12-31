"""Exercise both authenticated metadata routes and the unchanged multipart decision."""

import time
from unittest.mock import AsyncMock

import pytest

from routers import sync
from tests.unit.test_sync_poll_limit import poll_client, poll_lua, poll_redis  # noqa: F401
from utils.batch_pipeline import live_upload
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


def test_live_probe_recheck_state_independently(poll_client, monkeypatch, retry):
    payload = {'conversation_id': 'target', 'files': CLAIMS}
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01', 'X-Omi-Wal-Retry': retry}
    monkeypatch.setattr(live_upload, 'cached_record_wait', lambda *args: 'reservation_pending')
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
    has_receipts = False
    monkeypatch.setattr(live_upload.record_wal_handoff.receipts, 'has_receipts', lambda *args: has_receipts)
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
