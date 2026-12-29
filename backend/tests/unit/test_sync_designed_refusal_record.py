"""Designed sync-local-files 503s write exactly one guard-readable refusal record.

The Cloud Run rollout guard excludes a ``POST /v2/sync-local-files`` 503 from its
error rate only when a ``sync_upload_refused``
stdout line names that request's trace id (cloud-run-guard.json
``designed_refusals``). Failure 503s such as ``sync_dispatch_unavailable``, an
invalid fence setting failing closed, and a custody finalizer replacing the
handler's response write no record, so the guard counts them.
"""

import ast
import inspect
import logging
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from prometheus_client import REGISTRY

from tests.unit.test_sync_backfill_day_cap_upload import cap  # noqa: F401
from tests.unit.test_sync_capture_time_skew import client, _default_skew, _filename  # noqa: F401
from routers import sync as router
from database import record_custody_append, sync_jobs
from utils.sync import designed_refusal, upload_response_attribution
from utils.sync import record_token_lease as custody_lease

DAY = 86400
TRACE = '0af7651916cd43dd8448eb211c80319c'
DESIGNED_REASONS = {
    'sync_ledger_fence_cutover',
    'backfill_disabled',
    'backfill_day_cap',
    'retained_recovery_disabled',
    'capture_clock_identity_required',
    'repaired_clock_batch_declined',
}


def _records(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if 'sync_upload_refused' in line]


def _event(reason, trace=TRACE):
    return {'event': 'sync_upload_refused', 'status': 503, 'class': 'designed', 'reason': reason, 'trace': trace}


def _refuse(reason='backfill_day_cap', header=f'{TRACE}/1;o=1'):
    @designed_refusal.designed_refusal_outcome
    async def handler():
        designed_refusal.mark_designed_refusal(reason, header)
        return JSONResponse(status_code=503, content={'code': 'backfill_capacity'})

    return handler


async def _run(stack):
    try:
        return await stack()
    except HTTPException as error:
        return error


@pytest.mark.parametrize(
    'header, trace',
    [
        (f'{TRACE}/1;o=1', TRACE),
        (TRACE.upper() + '/77', TRACE),
        (TRACE, TRACE),
        (None, '-'),
        ('not-a-trace/1', '-'),
        (TRACE + 'ff/1', '-'),
    ],
)
@pytest.mark.asyncio
async def test_record_names_the_cloud_trace_id(capsys, header, trace):
    response = await designed_refusal.records_designed_refusals(_refuse(header=header))()
    assert response.status_code == 503
    assert _records(capsys) == [_event('backfill_day_cap', trace)]


@pytest.mark.asyncio
async def test_record_does_not_leak_free_text(capsys):
    await designed_refusal.records_designed_refusals(_refuse('private/file.wav'))()
    assert _records(capsys) == [_event('other')]


@pytest.mark.asyncio
async def test_a_raised_designed_503_is_recorded_once_and_still_raised(capsys):
    @designed_refusal.designed_refusal_outcome
    async def handler():
        designed_refusal.mark_designed_refusal('retained_recovery_disabled', TRACE)
        raise HTTPException(503, detail='Historical recovery is paused; retain local audio')

    raised = await _run(designed_refusal.records_designed_refusals(handler))
    assert isinstance(raised, HTTPException) and raised.status_code == 503
    assert len(_records(capsys)) == 1


@pytest.mark.asyncio
async def test_mark_without_the_outer_recorder_writes_nothing(capsys):
    await _refuse()()
    assert _records(capsys) == []


@pytest.mark.asyncio
async def test_a_wrapper_that_replaces_the_designed_503_leaves_it_unrecorded(capsys):
    inner = _refuse()

    async def replacing():
        await inner()
        return JSONResponse(status_code=503, content={'code': 'other'})

    response = await designed_refusal.records_designed_refusals(replacing)()
    assert response.status_code == 503
    assert _records(capsys) == []


def _custody_stack(monkeypatch, finish):
    monkeypatch.setattr(custody_lease.lease, 'token_lease_mode', lambda: 'on')
    monkeypatch.setattr(record_custody_append, 'finish', finish)

    @designed_refusal.designed_refusal_outcome
    async def handler():
        # The handler acquired a custody session, then refused by design.
        custody_lease._upload.get().update(uid='uid-1', cid='conv-1', session='custody:job-1')
        designed_refusal.mark_designed_refusal('retained_recovery_disabled', TRACE)
        return JSONResponse(status_code=503, content={'code': 'sync_batch_unavailable'})

    return designed_refusal.records_designed_refusals(custody_lease.custody_upload(handler))


@pytest.mark.asyncio
async def test_custody_finalizer_failure_after_a_designed_refusal_is_not_recorded(monkeypatch, capsys):
    def finish(*_a, **_k):
        raise RuntimeError('custody store unavailable')

    outcome = await _run(_custody_stack(monkeypatch, finish))
    # The finalizer's own 503 replaced the designed response: it must count.
    assert isinstance(outcome, HTTPException) and outcome.status_code == 503
    assert outcome.detail == 'Retain local audio and retry custody admission'
    assert _records(capsys) == []


@pytest.mark.asyncio
async def test_designed_refusal_is_recorded_when_custody_finalizes_cleanly(monkeypatch, capsys):
    finished = []
    outcome = await _run(_custody_stack(monkeypatch, lambda *a, **k: finished.append(k)))
    assert outcome.status_code == 503 and finished == [{'accepted': False, 'late_observed': False}]
    assert len(_records(capsys)) == 1


def test_recorder_is_outside_custody_and_capture_is_innermost():
    layers, fn = [], router.sync_local_files_v2
    while fn is not None:
        layers.append(fn.__code__.co_qualname)
        fn = getattr(fn, '__wrapped__', None)
    assert layers == [
        'observe_upload.<locals>.run',  # utils.sync.stuck_people: reads the final answer, never replaces it
        'records_designed_refusals.<locals>.run',
        'custody_upload.<locals>.run',
        'observe_upload.<locals>.run',
        'designed_refusal_outcome.<locals>.run',
        'sync_local_files_v2',
    ]


def _post(client, filename):
    return client.post(
        '/v2/sync-local-files',
        files=[('files', (filename, b'\x00' * 32, 'application/octet-stream'))],
        headers={'X-Cloud-Trace-Context': f'{TRACE}/1;o=1'},
    )


def test_over_cap_upload_writes_one_record_with_its_trace(client, cap, capsys):
    cap['seconds'] = 24 * 3600
    response = _post(client, _filename(-45 * DAY))
    assert response.status_code == 503, response.text
    records = _records(capsys)
    assert len(records) == 1
    assert records[0] == _event('backfill_day_cap')


@pytest.mark.parametrize('setting, recorded', [('standby', 1), (' STANDBY ', 1), ('stanby', 0), ('on', 0)])
def test_only_an_explicitly_configured_fence_standby_is_a_designed_refusal(
    client, monkeypatch, capsys, caplog, setting, recorded
):
    monkeypatch.setattr(router, 'get_sync_ledger_fence_mode', sync_jobs.get_sync_ledger_fence_mode)
    monkeypatch.setenv(sync_jobs.SYNC_LEDGER_FENCE_MODE_ENV, setting)
    with caplog.at_level(logging.INFO):
        response = _post(client, _filename(0))
    # Both answer the same fail-closed 503; only the configured cutover is designed.
    assert response.status_code == 503, response.text
    assert response.json()['code'] == 'sync_ledger_fence_cutover'
    assert len(_records(capsys)) == recorded
    invalid = [r for r in caplog.records if 'event=sync_ledger_fence_mode outcome=invalid_config' in r.getMessage()]
    assert bool(invalid) == (not recorded)


def test_repaired_clock_batch_decline_records_one_traced_retry(client, monkeypatch, capsys):
    monkeypatch.setenv('SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', 'true')
    monkeypatch.setenv(upload_response_attribution.SWITCH, 'true')
    monkeypatch.setattr(router, 'registered_record_response', AsyncMock(return_value=router.RecordUploadRoute.BATCH))
    decline = AsyncMock(return_value=None)
    monkeypatch.setattr(router, 'accept_batch_upload', decline)
    labels = {
        'route': '/v2/sync-local-files',
        'status': '503',
        'reason': 'sync_batch_unavailable',
        'branch': 'repaired_clock_batch_declined',
        'memo': '-',
    }
    before = REGISTRY.get_sample_value('omi_sync_upload_responses_total', labels) or 0
    stamp = int(router.time.time()) - 10
    response = _post(client, f'audio_omi_pcm16_16000_clkerequeued_{stamp}.bin')
    decline.assert_awaited_once()
    assert response.status_code == 503, response.text
    assert response.json()['code'] == 'sync_batch_unavailable'
    assert response.headers['Retry-After'] == '30'
    assert REGISTRY.get_sample_value('omi_sync_upload_responses_total', labels) == before + 1
    assert _records(capsys) == [_event('repaired_clock_batch_declined')]


def _mark_sites(tree):
    """Yield (reason, statement after the mark) for every mark, including one guarded by an ``if``."""

    def is_mark(statement):
        call = getattr(statement, 'value', None)
        return isinstance(call, ast.Call) and getattr(call.func, 'attr', None) == 'mark_designed_refusal'

    for node in ast.walk(tree):
        body = getattr(node, 'body', None)
        if not isinstance(body, list) or (isinstance(node, ast.If) and len(body) == 1 and is_mark(body[0])):
            continue  # A guarded mark is checked against the statement after its ``if``.
        for index, statement in enumerate(body):
            following = body[index + 1] if index + 1 < len(body) else None
            if is_mark(statement):
                yield statement.value.args[0].value, following
            elif isinstance(statement, ast.If) and not statement.orelse and len(statement.body) == 1:
                if is_mark(statement.body[0]):
                    yield statement.body[0].value.args[0].value, following


def test_each_designed_refusal_is_marked_once_right_before_its_503():
    """Every mark sits directly before a designed 503; failure 503s such as
    sync_dispatch_unavailable have none (the reason set is exhaustive)."""
    source = inspect.getsource(inspect.unwrap(router.sync_local_files_v2))
    reasons = []
    for reason, following in _mark_sites(ast.parse(source.lstrip())):
        reasons.append(reason)
        text = ast.unparse(following) if following is not None else ''
        if reason == 'repaired_clock_batch_declined':
            assert text == "return sync_unavailable_response('repaired_clock_batch_declined')"
            continue
        assert text.startswith(('return JSONResponse(', 'raise HTTPException(503')), text
        assert 'status_code=503' in text or text.startswith('raise HTTPException(503')
    assert sorted(reasons) == sorted(DESIGNED_REASONS)
    assert source.count('mark_designed_refusal(') == len(DESIGNED_REASONS)
    # No raw record bypasses the outer recorder.
    assert 'sync_upload_refused status=503' not in source
