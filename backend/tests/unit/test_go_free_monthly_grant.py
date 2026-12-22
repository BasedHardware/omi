"""SCA-7612: a free owner's Go-held sync audio is bounded by the edge's monthly allowance."""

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
        (managed(600), (600, PERIOD)),
        (managed(1), (1, PERIOD)),
        (managed(0), None),
        (managed(None), None),
        (managed(600, 'support_transcription_credit'), None),
        (managed(None, 'plan_unlimited'), None),
        (managed(None, 'byok'), None),
        (managed(None, 'marketplace_reviewer'), None),
        (managed(None, 'trial_charge_declined'), None),
        (TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted', limit_seconds=18000), None),
        (None, None),
    ],
)
def test_only_the_monthly_allowance_becomes_a_grant(allowance, want):
    assert go_session_intake.free_monthly_grant(allowance, PERIOD) == want


def test_the_ops_kill_stops_the_grant(monkeypatch):
    monkeypatch.setenv('BATCH_FREE_MONTHLY_GRANT_ENABLED', 'false')
    assert go_session_intake.free_monthly_grant(managed(600), PERIOD) is None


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
    return accept.await_args.kwargs['free_grant']


def test_the_sync_edge_hands_go_its_own_allowance_resolution(client, monkeypatch):
    assert sync_post(client, monkeypatch, gate=None, allowance=managed(900)) == (900, PERIOD)


def test_the_grant_is_zero_wherever_the_cloud_admission_policy_covers_the_owner(client, monkeypatch):
    assert sync_post(client, monkeypatch, gate='true', allowance=managed(900)) is None


def test_support_credit_is_not_a_monthly_grant(client, monkeypatch):
    assert sync_post(client, monkeypatch, gate=None, allowance=managed(900, 'support_transcription_credit')) is None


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


def test_the_grant_is_signed_over_the_request_and_the_proof_subject(monkeypatch):
    seen = call_headers(monkeypatch, byok=False, grant=(600, '2026-12'))
    subject = seen['X-Omi-Session-Owner'].split('.')[0]
    claim, signature = seen['X-Omi-Free-Grant'].split('.')
    mac = hmac.digest(
        b'k' * 32, f'grant\nPOST\n{go_session.ADMISSION_PATH}\n{subject}\n{claim}'.encode(), hashlib.sha256
    )
    assert claim == '600:2026-12' and signature == go_session._b64(mac)


@pytest.mark.parametrize(
    'kwargs', [{'byok': False}, {'byok': True, 'grant': (600, '2026-12')}, {'grant': (600, '2026-12')}]
)
def test_no_grant_header_without_a_platform_funded_grant(monkeypatch, kwargs):
    assert 'X-Omi-Free-Grant' not in call_headers(monkeypatch, **kwargs)


def test_the_grant_carries_the_month_taken_before_the_allowance_was_read():
    assert go_session_intake.free_monthly_grant(managed(600), '2020-01') == (600, '2020-01')
