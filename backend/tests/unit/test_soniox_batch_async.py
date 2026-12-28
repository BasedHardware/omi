"""Async provider waits borrow no executor or HTTP permit between requests."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from utils.stt import soniox_batch as module
from tests.unit.test_soniox_batch import FILE, TRANSCRIPTION, TRANSCRIPT


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv('SONIOX_API_KEY', 'synthetic-only-key')
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'true')
    module._DEFERRED_CLEANUP.clear()
    yield
    module._DEFERRED_CLEANUP.clear()


@pytest.mark.asyncio
async def test_transcription_still_processing_at_deadline_is_deleted_by_a_later_call(monkeypatch):
    monkeypatch.setattr('database.redis_db.r', None)
    now, calls, processing = [0.0], [], [True]

    async def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == 'DELETE':
            if request.url.path.startswith('/v1/transcriptions/') and processing[0]:
                return httpx.Response(409)
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        status = 'processing' if processing[0] else 'completed'
        if request.url.path.endswith('/transcript'):
            return httpx.Response(200, json=TRANSCRIPT)
        return httpx.Response(201 if request.method == 'POST' else 200, json={'id': TRANSCRIPTION, 'status': status})

    async def sleep(seconds):
        now[0] += seconds
        await asyncio.sleep(0)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(module.SonioxBatchError):
            await module.transcribe_async(b'synthetic', 5, client=client, clock=lambda: now[0], sleep=sleep)
        assert list(module._DEFERRED_CLEANUP) == [f'/transcriptions/{TRANSCRIPTION}']
        processing[0], calls[:] = False, []
        await module.transcribe_async(b'synthetic', 5, client=client, clock=lambda: now[0], sleep=sleep)
    assert calls.count(('DELETE', f'/v1/transcriptions/{TRANSCRIPTION}')) == 2
    assert not module._DEFERRED_CLEANUP


@pytest.mark.asyncio
async def test_poll_wait_releases_http_permit_and_never_repeats_submission():
    calls, sleeps, semaphore = [], [], asyncio.Semaphore(1)
    statuses = iter(['processing', 'completed'])

    async def handler(request):
        calls.append((request.method, request.url.path))
        assert request.headers['authorization'] == 'Bearer synthetic-only-key'
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        if request.method == 'POST':
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'queued'})
        if request.url.path.endswith('/transcript'):
            return httpx.Response(200, json=TRANSCRIPT)
        return httpx.Response(200, json={'status': next(statuses)})

    async def sleep(seconds):
        assert semaphore._value == 1
        sleeps.append(seconds)
        await asyncio.sleep(0)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        words, language = await module.transcribe_async(
            b'synthetic', 5, client=client, semaphore=semaphore, sleep=sleep
        )
    assert [word['text'] for word in words] == ['Synthetic', 'fixture.'] and language == 'vi'
    assert sum(method == 'POST' for method, _ in calls) == 2
    assert len(sleeps) == 2
    assert calls[-2:] == [('DELETE', f'/v1/transcriptions/{TRANSCRIPTION}'), ('DELETE', f'/v1/files/{FILE}')]


@pytest.mark.asyncio
async def test_queued_deadline_is_bounded_without_retry():
    now, calls = [0.0], []

    async def handler(request):
        calls.append(request.method)
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        return httpx.Response(200, json={'id': TRANSCRIPTION, 'status': 'queued'})

    async def sleep(seconds):
        now[0] += seconds
        await asyncio.sleep(0)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(module.SonioxBatchError):
            await module.transcribe_async(b'synthetic', 5, client=client, clock=lambda: now[0], sleep=sleep)
    assert calls.count('POST') == 2 and calls.count('GET') < 60
    assert now[0] == 120


@pytest.mark.asyncio
async def test_cancelled_poll_cleans_only_its_resources_without_resubmission():
    entered, calls = asyncio.Event(), []

    async def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        if request.method == 'POST':
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'queued'})
        entered.set()
        await asyncio.Event().wait()

    async def sleep(_):
        await asyncio.sleep(0)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        task = asyncio.create_task(module.transcribe_async(b'synthetic', 5, client=client, sleep=sleep))
        await asyncio.wait_for(entered.wait(), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert sum(method == 'POST' for method, _ in calls) == 2
    assert sum(method == 'DELETE' for method, _ in calls) == 2


@pytest.mark.asyncio
async def test_http_queue_wait_counts_against_deadline(monkeypatch):
    # Only the timeout path is exercised: the semaphore never opens. Keep the
    # real-clock budget large enough for loaded CI runners (#22758/#22767).
    monkeypatch.setattr(module, 'DEADLINE_SECONDS', 1.0)
    client = AsyncMock()
    with pytest.raises(module.SonioxBatchError):
        await module.transcribe_async(b'synthetic', 5, client=client, semaphore=asyncio.Semaphore(0))
    client.request.assert_not_called()


@pytest.mark.asyncio
async def test_kill_switch_off_prevents_even_an_upload(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'false')
    client = AsyncMock()
    with pytest.raises(module.SonioxBatchError):
        await module.transcribe_async(b'synthetic', 5, client=client)
    client.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['upload', 'create', 'poll', 'transcript'])
async def test_async_http_error_retries_are_bounded_and_never_become_empty(stage, caplog):
    calls = []

    async def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == 'DELETE':
            return httpx.Response(204)
        point = (
            'upload'
            if request.url.path == '/v1/files'
            else (
                'create'
                if request.method == 'POST'
                else 'transcript' if request.url.path.endswith('/transcript') else 'poll'
            )
        )
        if point == stage:
            return httpx.Response(500, text='PRIVATE_SENTINEL')
        if point == 'upload':
            return httpx.Response(201, json={'id': FILE})
        return httpx.Response(200, json={'id': TRANSCRIPTION, 'status': 'queued' if stage == 'poll' else 'completed'})

    async def sleep(_):
        await asyncio.sleep(0)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(module.SonioxBatchError):
            await module.transcribe_async(b'synthetic', 5, client=client, sleep=sleep)
    assert sum(method == 'POST' and path == '/v1/transcriptions' for method, path in calls) == (
        0 if stage == 'upload' else 1
    )
    assert sum(method == 'POST' and path == '/v1/files' for method, path in calls) == (3 if stage == 'upload' else 1)
    assert 'PRIVATE_SENTINEL' not in caplog.text


class _BlocksSecondPermit:
    """Opens for the upload and cleanup, never for the paid POST /transcriptions."""

    def __init__(self):
        self.entries = 0

    async def __aenter__(self):
        self.entries += 1
        if self.entries == 2:
            await asyncio.Event().wait()

    async def __aexit__(self, *_exc):
        return False


def _upload_only_handler(calls):
    async def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        raise AssertionError('the paid POST must not leave the process')

    return handler


@pytest.mark.asyncio
async def test_permit_wait_timeout_before_paid_post_is_not_submitted(monkeypatch):
    monkeypatch.setattr(module, 'DEADLINE_SECONDS', 0.5)
    calls = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(_upload_only_handler(calls))) as client:
        with pytest.raises(module.SonioxBatchError) as error:
            await module.transcribe_async(b'synthetic', 5, client=client, semaphore=_BlocksSecondPermit())
    assert error.value.kind == 'timeout' and error.value.submitted is False
    assert ('POST', '/v1/transcriptions') not in calls
    assert ('DELETE', f'/v1/files/{FILE}') in calls


@pytest.mark.asyncio
async def test_allowance_observation_failure_before_paid_post_is_not_submitted(monkeypatch):
    from utils.stt import allowance_watch

    async def fail(*_args, **_kwargs):
        raise RuntimeError('synthetic observation failure')

    monkeypatch.setattr(allowance_watch, 'observe_async', fail)
    calls = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(_upload_only_handler(calls))) as client:
        with pytest.raises(module.SonioxBatchError) as error:
            await module.transcribe_async(b'synthetic', 5, client=client)
    assert error.value.submitted is False
    assert ('POST', '/v1/transcriptions') not in calls
    assert ('DELETE', f'/v1/files/{FILE}') in calls


@pytest.mark.asyncio
async def test_polling_continues_past_sixty_reads_until_the_deadline():
    now, polls = [0.0], [0]

    async def handler(request):
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        if request.method == 'POST':
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'queued'})
        if request.url.path.endswith('/transcript'):
            return httpx.Response(200, json=TRANSCRIPT)
        polls[0] += 1
        return httpx.Response(200, json={'status': 'completed' if polls[0] > 70 else 'processing'})

    async def sleep(_seconds):
        now[0] += 0.5  # A provider answering early: 71 polls stay well inside the deadline.
        await asyncio.sleep(0)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        words, _ = await module.transcribe_async(b'synthetic', 5, client=client, clock=lambda: now[0], sleep=sleep)
    assert [word['text'] for word in words] == ['Synthetic', 'fixture.']
    assert polls[0] == 71 and now[0] < module.DEADLINE_SECONDS


@pytest.mark.asyncio
@pytest.mark.parametrize('block', ['upload', 'retry', 'submit'])
async def test_dispatch_denial_precedes_each_audio_post_and_preserves_cleanup(block):
    from utils.batch_pipeline import vendor_admission

    calls, billable_checks = [], []

    def check(billable):
        billable_checks.append(billable)
        if block == 'upload' or calls:
            raise TimeoutError()

    async def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == 'DELETE':
            return httpx.Response(204)
        if block == 'retry':
            return httpx.Response(429)
        return httpx.Response(201, json={'id': FILE})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with vendor_admission.attempt('t', dispatch_check=check), pytest.raises(module.SonioxBatchError) as error:
            await module.transcribe_async(b'synthetic', 5, client=client, sleep=AsyncMock())
    assert error.value.kind == 'admission_refused' and not error.value.submitted
    assert (
        calls
        == {
            'upload': [],
            'retry': [('POST', '/v1/files')],
            'submit': [('POST', '/v1/files'), ('DELETE', f'/v1/files/{FILE}')],
        }[block]
    )
    # The upload carries audio but only the submission is paid.
    assert billable_checks == {'upload': [False], 'retry': [False, False], 'submit': [False, True]}[block]


@pytest.mark.asyncio
async def test_timeout_inside_dispatch_is_not_a_submission(monkeypatch):
    from utils.batch_pipeline import vendor_admission

    async def slow_check(self, request):
        await asyncio.Event().wait()  # Never answers: only the timeout path is exercised.
        yield request

    monkeypatch.setattr(module, 'DEADLINE_SECONDS', 0.5)
    monkeypatch.setattr(vendor_admission.AudioDispatch, 'async_auth_flow', slow_check)
    handler = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with vendor_admission.attempt('t', dispatch_check=lambda billable: None), pytest.raises(
            module.SonioxBatchError
        ) as error:
            await module.transcribe_async(b'synthetic', 5, client=client)
    assert error.value.kind == 'admission_refused' and not error.value.submitted
    handler.assert_not_called()
