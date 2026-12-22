"""Synthetic HTTP regressions for joining final sync refusals to Cloud Run traces."""

import json

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from database.batch_pipeline_privacy import BatchPrivacyReason
from tests.unit.test_record_wal_handoff import world  # noqa: F401
from tests.unit.test_record_wal_rollover import FIRST, conflict, observed_post, rollover  # noqa: F401
from tests.unit.test_record_wal_rollover_s1 import archived, claim, evidence  # noqa: F401
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from tests.unit.test_sync_upload_response_attribution import SYNC, _client
from utils.batch_pipeline import live_upload as live
from utils.sync import (
    admission_responses,
    record_token_lease,
    capture_receipt_telemetry as receipt,
    upload_response_attribution as attribution,
)

TRACE = 'ab123456abcdef00' * 2
HEADERS = {'X-Cloud-Trace-Context': TRACE.upper() + '/123;o=1'}
EVENT = 'sync_upload_decision'


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.delenv(attribution.SWITCH, raising=False)
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'test-project')


def events(capsys):
    found = []
    for line in capsys.readouterr().out.splitlines():
        if not line.startswith('{'):
            continue
        row = json.loads(line)
        if row.get('event') in (EVENT, receipt.EVENT):
            assert len(line.encode()) + 1 <= 512
            found.append(row)
    return found


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('s1', [False, True])
def test_actual_rollover_refusal_and_replay(archived, route, s1, capsys):
    headers = HEADERS | (evidence(claim(archived.name)) if s1 else {})
    prefix = 's1_' if s1 else ''
    assert observed_post(archived, prefix + 'replayed', route, headers=headers).status_code == 202
    assert not events(capsys)
    archived.rows[FIRST]['deleted'] = True
    outcome = prefix + 'authority_refused'
    conflict(observed_post(archived, outcome, route, headers=headers))
    assert events(capsys) == [
        {
            'event': EVENT,
            'severity': 'INFO',
            'status_code': 409,
            'route': route,
            'reason': 'record_capture_conflict',
            'branch': 'session_mismatch',
            'rollover': outcome,
            'logging.googleapis.com/trace': f'projects/test-project/traces/{TRACE}',
        }
    ]


@pytest.mark.parametrize('path', [SYNC, receipt.ROUTE])
def test_pending_has_one_trace_even_without_a_designed_refusal(path, capsys):
    async def endpoint():
        return live._pending(live.RecordUploadWait.COVERAGE_CHECK_FAILED, path='coverage', memo='off')

    response = _client(endpoint, path=path).post(path, headers=HEADERS)
    assert response.status_code == 503 and response.json()['code'] == 'record_capture_pending'
    [event] = events(capsys)
    assert event['event'] == (EVENT if path == SYNC else receipt.EVENT)
    assert (event['reason'], event['branch']) == ('coverage_check_failed', 'coverage')
    assert event['logging.googleapis.com/trace'] == f'projects/test-project/traces/{TRACE}'


@pytest.mark.parametrize(
    'trace',
    [
        None,
        'x',
        '0' * 32 + '/1',
        TRACE + '/0',
        TRACE + '/18446744073709551616',
        TRACE + '/42;o=1private',
        TRACE + '/1;o=0\nprivate',
    ],
)
def test_no_unvalidated_values_in_record(trace, capsys):
    answer = JSONResponse({'code': 'private', 'title': 'private'}, status_code=409, headers={'X-Private': 'private'})
    receipt.mark(answer, reason='private', branch='private', memo='private')
    attribution.mark_rollover(answer, 'private')
    obs = attribution.begin(SYNC)
    obs.finish(answer, headers=[] if trace is None else [(b'x-cloud-trace-context', trace.encode())])
    obs.finish(answer)
    [event] = events(capsys)
    assert event['reason'] == event['branch'] == 'unknown'
    assert 'private' not in json.dumps(event)
    assert 'logging.googleapis.com/trace' not in event


def test_replaced_answer_does_not_inherit_rollover_or_exception_text(capsys, monkeypatch):
    async def fail_finish(*args, **kwargs):
        raise OSError('private')

    monkeypatch.setattr(record_token_lease.lease, 'token_lease_mode', lambda: 'on')
    monkeypatch.setattr(record_token_lease, 'run_blocking', fail_finish)

    @record_token_lease.custody_upload
    async def endpoint():
        record_token_lease._upload.get().update(uid='private', cid='private', session='custody:private')
        inner = live._custody_conflict(live._ConflictBranch.SESSION_MISMATCH)
        attribution.mark_rollover(inner, 'partial', s1=True)
        return inner

    response = _client(endpoint).post(SYNC + '?conversation_id=private', headers=HEADERS)
    assert response.status_code == 503 and 'private' not in response.text
    [event] = events(capsys)
    assert event['status_code'] == 503 and event['branch'] == 'custody_lease'
    assert event['reason'] == 'custody_finish_unavailable'
    assert 'private' not in json.dumps(event) and 'rollover' not in event


def test_false_replay_never_logged_as_success(capsys):
    answer = live._custody_conflict(live._ConflictBranch.SESSION_MISMATCH)
    attribution.mark_rollover(answer, 'replayed', s1=True)
    attribution.begin(SYNC).finish(answer)
    [event] = events(capsys)
    assert event['rollover'] == 's1_unknown'


def test_other_methods_and_kill_switch_preserve_only_legacy_receipt_503(monkeypatch, capsys):
    async def endpoint():
        return JSONResponse({'code': 'record_capture_pending'}, status_code=503)

    _client(endpoint, methods=('PUT',)).put(SYNC, headers=HEADERS)
    _client(endpoint, path='/other').post('/other', headers=HEADERS)
    monkeypatch.setenv(attribution.SWITCH, 'off')
    _client(endpoint).post(SYNC, headers=HEADERS)
    _client(endpoint, path=receipt.ROUTE).post(receipt.ROUTE, headers=HEADERS)
    [event] = events(capsys)
    assert event['event'] == receipt.EVENT and 'logging.googleapis.com/trace' not in event


def test_all_branches_are_closed_and_all_rollover_refusals_keep_their_prefix(capsys):
    for enum in (BatchPrivacyReason, live.ReplayMismatch, live.RecordUploadWait, live._ConflictBranch):
        assert {reason.value for reason in enum} <= attribution._LOG_BRANCHES
    assert admission_responses._UNLISTED_PRIVACY_TEXTS <= attribution._LOG_BRANCHES
    for route in attribution.ROUTES:
        for s1, unsigned, prefix in ((False, False, ''), (True, False, 's1_'), (True, True, 'unsigned_')):
            for reason in attribution._ROLLOVER_REFUSALS:
                answer = live._custody_conflict(live._ConflictBranch.SESSION_MISMATCH)
                attribution.mark_rollover(answer, reason, s1=s1, unsigned=unsigned)
                attribution.begin(route).finish(answer)
                [event] = events(capsys)
                assert event['rollover'] == prefix + reason


@pytest.mark.parametrize('path', [SYNC, receipt.ROUTE])
@pytest.mark.parametrize('status', [400, 401, 403, 409, 413, 422, 429, 500, 503, 504, 599])
def test_final_http_refusals_are_bounded_even_for_hostile_markers(path, status, capsys):
    async def endpoint():
        answer = JSONResponse({'code': 'private', 'message': 'private'}, status_code=status)
        receipt.mark(answer, reason='private', branch='private', memo='private')
        return answer

    response = _client(endpoint, path=path).post(
        path + '?owner=private', headers={**HEADERS, 'Authorization': 'private'}
    )
    assert response.status_code == status
    [event] = events(capsys)
    assert event['status_code'] == status
    assert event['reason'] == event['branch'] == 'unknown'
    assert 'private' not in json.dumps(event)


def test_decision_matches_request_trace_context_and_no_cross_request_leak(capsys):
    async def endpoint():
        return JSONResponse({'code': 'invalid_file', 'detail': 'private'}, status_code=400)

    caller = _client(endpoint)
    caller.post(SYNC, headers={**HEADERS, 'traceparent': '00-' + 'e' * 32 + '-0000000000000001-01'})
    caller.post(SYNC)
    first, second = events(capsys)
    assert first.pop('logging.googleapis.com/trace') == 'projects/test-project/traces/' + 'e' * 32
    assert first == second
    assert first['reason'] == 'invalid_file' and first['branch'] == 'body_code'


def test_failed_log_sink_does_not_change_answer(monkeypatch):
    def fail(*args):
        raise OSError('broken log sink')

    monkeypatch.setattr(receipt, 'emit', fail)

    async def endpoint():
        return JSONResponse({'code': 'invalid_file'}, status_code=400)

    response = _client(endpoint).post(SYNC, headers=HEADERS)
    assert response.status_code == 400 and response.json() == {'code': 'invalid_file'}


def test_unmarked_receipt_503_preserves_old_dimensions_with_typed_body_code(capsys):
    async def endpoint():
        return JSONResponse({'code': 'record_capture_pending'}, status_code=503)

    _client(endpoint, path=receipt.ROUTE).post(receipt.ROUTE, headers=HEADERS)
    [event] = events(capsys)
    assert event['event'] == receipt.EVENT and event['body_code'] == 'record_capture_pending'
    assert (event['reason'], event['branch'], event['memo']) == ('unknown', '-', '-')


def test_longest_allowed_legacy_fields_fit_in_one_bounded_record(capsys, monkeypatch):
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'a' * 30)
    answer = HTTPException(503, detail='private')
    receipt.mark(
        answer,
        reason=max(attribution.REASONS, key=len),
        branch=max(attribution._LOG_BRANCHES, key=len),
        memo='miss',
    )
    attribution.begin(receipt.ROUTE).finish(answer, headers=[(b'x-cloud-trace-context', (TRACE + '/1').encode())])
    [event] = events(capsys)
    assert 'logging.googleapis.com/trace' in event and 'private' not in json.dumps(event)


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize(
    'scenario,manifest,claims',
    [
        ('absent', 'absent', 'parsed'),
        ('empty', 'unverified', 'parsed'),
        ('bad_signature', 'unverified', 'parsed'),
        ('unbound', 'unbound', 'parsed'),
        ('malformed', 'bound', 'invalid'),
        ('extended', 'bound', 'parsed'),
    ],
)
def test_capture_skip_reports_only_completed_checks(
    archived, route, scenario, manifest, claims, capsys, monkeypatch, client
):
    from config.policy import BatchUnitPolicy
    from routers import sync as router

    monkeypatch.setattr(router, 'ramp_admission_policy', lambda *a, **kw: BatchUnitPolicy(live_admission_enabled=True))
    headers = HEADERS | evidence(claim(archived.name))
    key = 'X-Omi-Sync-Capture-Manifest'
    if scenario == 'absent':
        send = client.post

        def without_manifest(*args, **kwargs):
            kwargs['headers'].pop(key)
            return send(*args, **kwargs)

        monkeypatch.setattr(client, 'post', without_manifest)
    elif scenario in ('empty', 'bad_signature'):
        headers[key] = '' if scenario == 'empty' else 'private'
    elif scenario == 'unbound':
        monkeypatch.setattr(router, '_capture_matches_server_conversation', lambda *a, **kw: False)
    elif scenario == 'malformed':
        headers['X-Omi-Capture-Evidence'] = 'private'
    else:
        headers.update(evidence(claim(archived.name, position={'kind': 'private'})))

    response = observed_post(archived, 'skip_capture_evidence', route, headers=headers)
    conflict(response)
    archived.load.assert_not_called()
    [event] = events(capsys)
    assert event['capture_manifest'] == manifest
    assert event['capture_claims'] == claims
    assert event['rollover'] == 'skip_capture_evidence'
    assert 'private' not in json.dumps(event) and archived.name not in json.dumps(event)
    assert 'capture_manifest' not in response.text and 'capture_claims' not in response.text
