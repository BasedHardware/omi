"""SCA-7612: Go admission obeys the sync edge's one allowance decision."""

from datetime import datetime, timezone
import hashlib
import hmac
from unittest.mock import AsyncMock, Mock

from fastapi.responses import JSONResponse
import pytest

from routers import sync
from tests.unit.test_sync_capture_time_skew import client, _default_skew, _filename  # noqa: F401
from utils.batch_pipeline import go_session, go_session_intake
from utils.transcription_allowance import TranscriptionAllowance

PERIOD = datetime.now(timezone.utc).strftime('%Y-%m')


def managed(seconds, reason='plan_within_allowance'):
    return TranscriptionAllowance('managed', seconds, reason, limit_seconds=18000)


@pytest.mark.parametrize(
    'allowance, want',
    [
        (managed(600), (600, PERIOD)),  # free, Plus under its limit
        (managed(1), (1, PERIOD)),
        (managed(600, 'support_transcription_credit'), (600, PERIOD)),
        (managed(None, 'plan_unlimited'), ('funded', PERIOD)),
        (managed(None, 'marketplace_reviewer'), ('funded', PERIOD)),
        (managed(None, 'trial_charge_declined'), ('funded', PERIOD)),
        (managed(None, 'plan_unlimited_promo'), ('funded', PERIOD)),
        (managed(None, 'first_pairing_window'), ('funded', PERIOD)),
        (managed(0), (0, PERIOD)),
        (managed(None, 'byok'), None),
        (TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted', limit_seconds=18000), (0, PERIOD)),
        (TranscriptionAllowance('on_device', 0, 'usage_budget_exhausted', limit_seconds=0), (0, PERIOD)),
        (None, None),
    ],
)
def test_the_edge_signs_its_whole_allowance_decision(allowance, want):
    assert go_session_intake.allowance_claim(allowance, PERIOD) == want


@pytest.mark.parametrize('reason', ['allowance_unavailable', 'usage_invalid'])
def test_an_unresolved_answer_is_a_retryable_error_never_left_for_go_to_work_out(reason):
    with pytest.raises(go_session_intake.GoAdmissionUnavailable):
        go_session_intake.allowance_claim(TranscriptionAllowance('on_device', 0, reason, limit_seconds=0), PERIOD)


def test_an_old_edge_or_a_path_with_no_decision_signs_nothing():
    assert go_session_intake.allowance_claim(None, PERIOD) is None


def test_the_ops_kill_stops_the_claim(monkeypatch):
    monkeypatch.setenv('BATCH_FREE_MONTHLY_GRANT_ENABLED', 'false')
    assert go_session_intake.allowance_claim(managed(600), PERIOD) is None


def sync_post(client, monkeypatch, *, gate, allowance):
    if gate is None:
        monkeypatch.delenv('CLOUD_ADMISSION_GATE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', gate)
    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'batch'}))
    monkeypatch.setattr(sync, 'lever_enabled', lambda *args: True)
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', Mock(return_value=allowance))
    monkeypatch.setattr(sync, 'registered_record_response', AsyncMock(return_value=sync.RecordUploadRoute.BATCH))
    monkeypatch.setattr(sync, 'accept_batch_upload', accept)
    response = client.post(
        '/v2/sync-local-files', files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))]
    )
    assert response.status_code == 202
    return accept.await_args.kwargs['allowance_claim']()


def test_the_sync_edge_hands_go_its_own_allowance_resolution(client, monkeypatch):
    assert sync_post(client, monkeypatch, gate=None, allowance=managed(900)) == (900, PERIOD)


def test_an_unlimited_decision_is_signed_funded(client, monkeypatch):
    assert sync_post(client, monkeypatch, gate=None, allowance=managed(None, 'plan_unlimited')) == ('funded', PERIOD)


def test_a_decision_under_the_cloud_admission_policy_is_signed_too(client, monkeypatch):
    assert sync_post(client, monkeypatch, gate='true', allowance=managed(None, 'plan_unlimited')) == ('funded', PERIOD)


def call_headers(monkeypatch, **kwargs):
    monkeypatch.setattr(go_session.time, 'time', lambda: 1_800_000_000.0)
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://workerd.internal', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'k' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda request, audience: 'token')
    seen = {}

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def stream(method, url, *, headers, **_):
        seen.update(headers)
        return Response()

    monkeypatch.setattr(go_session.httpx, 'stream', stream)
    monkeypatch.setattr(go_session, 'read_workerd_receipt', lambda response, limit: '{}')
    go_session._call('POST', go_session.ADMISSION_PATH, 'owner', b'{}', **kwargs)
    return seen


def test_go_wal_overlap_switch_only_disables_new_comparisons(monkeypatch):
    monkeypatch.delenv('BATCH_GO_WAL_OVERLAP_ENABLED', raising=False)
    assert 'X-Omi-Session-WAL-Overlap' not in call_headers(monkeypatch, byok=False)
    monkeypatch.setenv('BATCH_GO_WAL_OVERLAP_ENABLED', 'off')
    assert call_headers(monkeypatch, byok=False)['X-Omi-Session-WAL-Overlap'] == 'off'


def test_the_claim_is_signed_over_the_request_and_the_proof_subject(monkeypatch):
    seen = call_headers(monkeypatch, byok=False, grant=(600, '2026-12'))
    subject = seen['X-Omi-Session-Owner'].split('.')[0]
    claim, signature = seen['X-Omi-Allowance'].split('.')
    mac = hmac.digest(
        b'k' * 32, f'allowance\nPOST\n{go_session.ADMISSION_PATH}\n{subject}\n{claim}'.encode(), hashlib.sha256
    )
    assert claim == '600:2026-12' and signature == go_session._b64(mac)


@pytest.mark.parametrize(
    'kwargs', [{'byok': False}, {'byok': True, 'grant': (600, '2026-12')}, {'grant': (600, '2026-12')}]
)
def test_no_allowance_header_without_a_platform_funded_claim(monkeypatch, kwargs):
    assert 'X-Omi-Allowance' not in call_headers(monkeypatch, **kwargs)


def test_the_claim_carries_the_month_taken_before_the_allowance_was_read():
    assert go_session_intake.allowance_claim(managed(600), '2020-01') == (600, '2020-01')


def test_a_funded_claim_is_signed_like_seconds(monkeypatch):
    seen = call_headers(monkeypatch, byok=False, grant=('funded', '2026-12'))
    claim = seen['X-Omi-Allowance'].split('.')[0]
    assert claim == 'funded:2026-12'
