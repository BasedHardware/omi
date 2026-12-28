"""A question asked by voice ends after 45 seconds, and nothing of its sound leaves for a recogniser after that."""

import asyncio
import functools
import threading
import time
import wave
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from utils import chat, executors
from utils.batch_pipeline import vendor_admission
from utils.executors import ExecutorSaturatedError, sync_executor
from utils.stt import pre_recorded, soniox_batch
from utils.stt.outcomes import TranscriptionFailure, failure_from_exception
from utils.stt.server_text_send import SourceUnavailable
from utils.stt.vendor_guard import VENDOR_AUDIO_SECONDS, reset_vendor_guard_for_tests

FILE, JOB = '11111111-1111-1111-1111-111111111111', '22222222-2222-2222-2222-222222222222'
OWN = {f'/v1/files/{FILE}', f'/v1/transcriptions/{JOB}'}
OLD = [f'/transcriptions/{number}' for number in range(3)]
SOUND = b'\x01\x00' * 20 * 16000
ANSWERS = {
    'velma-2-language-detection-batch': {'predicted_language_code': 'en', 'confidence': 0.99},
    'velma-2-stt-batch': {'utterances': [{'text': 'in time', 'duration_ms': 900}]},
    '/v1/files': {'id': FILE},
    '/v1/transcriptions': {'id': JOB, 'status': 'completed'},
    '/transcript': {'text': 'Hello', 'tokens': [{'text': 'Hello', 'start_ms': 0, 'end_ms': 900, 'language': 'en'}]},
    '/v1/transcribe': {'text': 'in time', 'segments': []},
    '/v2/language': {
        'language': 'en',
        'language_probability': 0.99,
        'p_supported': 0.99,
        'audio_seconds': 20.0,
    },
}


class Asked(Exception):
    """The question has its words and goes on to the answer, which these tests leave out."""


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Every recogniser behind its real client. A request to ``connecting`` gets its connection at ``connected``."""
    reset_vendor_guard_for_tests()
    clip = tmp_path / 'question.wav'
    with wave.open(str(clip), 'wb') as writer:
        writer.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        writer.writeframes(SOUND)
    for name, value in {
        'MODULATE_API_KEY': 'synthetic-test-key',
        'SONIOX_API_KEY': 'synthetic-test-key',
        'STT_PRERECORDED_MODEL': 'modulate-velma-2',
        'STT_GPU_FLEET_OFF': 'true',
        'HOSTED_LID_API_URL': '',
    }.items():
        monkeypatch.setenv(name, value)
    world = SimpleNamespace(
        clip=str(clip),
        connecting='nothing',
        connected=threading.Event(),
        hangs=threading.Event(),
        sending='nothing',
        downloads=0,
        polls=0,
        removals=[],
        removal=lambda path: 204,
        largest=0,
        bodies={},
        refusals={},
        left=threading.Event(),
    )

    def hang():
        world.hangs.set()
        assert world.connected.wait(20)
        return True

    world.hang = hang

    class Network(httpx.BaseTransport):
        def handle_request(self, request):
            path = request.url.path
            if request.url.host == 'signed.test':
                world.downloads += 1
                return httpx.Response(200, content=clip.read_bytes())
            name = next((name for name in ANSWERS if path.endswith(name)), 'deleted')
            if request.method == 'DELETE':
                world.removals.append(path)
                return httpx.Response(world.removal(path))
            if name == 'deleted':
                world.polls += 1
                if world.polls == 1:
                    hang()
                return httpx.Response(
                    200, json={'id': JOB, 'status': 'completed' if world.polls == 3 else 'processing'}
                )
            if name == world.connecting:
                hang()
            pieces = []
            try:
                for piece in request.stream:
                    pieces.append(piece)
                    world.largest = max(world.largest, len(piece))
                    if name == world.sending and len(piece) > 1000:
                        hang()
                assert sum(map(len, pieces)) == int(request.headers.get('content-length', 0)), 'all of the body'
            finally:
                world.bodies.setdefault(name, []).append(b''.join(pieces))
            return httpx.Response(world.refusals.get(name, 200), json=ANSWERS[name])

    real = httpx.Client
    network = lambda **options: real(transport=Network(), **options)

    monkeypatch.setattr(pre_recorded.httpx, 'Client', network)
    soniox = functools.partial(
        soniox_batch.transcribe,
        client_factory=network,
        sleep=lambda seconds: None,
    )
    monkeypatch.setattr(pre_recorded, 'soniox_transcribe', soniox)
    world.stage = Mock(return_value=('https://signed.test/audio', None))
    monkeypatch.setattr(chat, '_prepare_voice_message_url', world.stage)
    world.speech_check = Mock(return_value=False)
    monkeypatch.setattr(chat, '_validated_wav_is_silent', world.speech_check)
    # The last thing a worker does.
    monkeypatch.setattr(chat, 'schedule_syncing_temporal_file_deletion', lambda receipt: world.left.set())
    monkeypatch.setattr(chat, 'postprocess_words', Mock(side_effect=pre_recorded.postprocess_words))
    monkeypatch.setattr(chat.chat_db, 'get_chat_session', Mock(side_effect=Asked))
    soniox_batch._DEFERRED_CLEANUP.clear()
    monkeypatch.setattr(Clock, 'ahead', 0.0)
    monkeypatch.setattr(vendor_admission, 'monotonic', lambda: time.monotonic() + Clock.ahead)
    yield world
    world.connected.set()
    soniox_batch._DEFERRED_CLEANUP.clear()


class Clock(asyncio.SelectorEventLoop):
    """The clock of the question, for its timer and its worker. It can be put forward, so no test waits 45 seconds."""

    ahead = 0.0

    def time(self):
        return super().time() + Clock.ahead


async def pass_seconds(seconds):
    Clock.ahead += seconds
    for _ in range(50):
        await asyncio.sleep(0)


def run(work):
    with asyncio.Runner(debug=True, loop_factory=Clock) as runner:  # Refuses a call from another thread.
        return runner.run(work)


def ask(world, language='en', *, ends_after=None):
    """How the chat stream up to its words ended. ``ends_after``: these seconds pass once a step hangs."""

    async def drain():
        stream = chat.process_voice_message_segment_stream(world.clip, 'u', language=language, register_answer=Mock())
        words = asyncio.ensure_future(anext(stream))
        if ends_after is not None:
            assert await asyncio.to_thread(world.hangs.wait, 20)
            for Clock.ahead, ended in ((ends_after - 1, False), (ends_after, True)):
                for _ in range(20):
                    await asyncio.sleep(0)
                assert words.done() is ended, f'after {Clock.ahead} seconds'
        with pytest.raises(Exception) as raised:
            await words
        return raised.value

    return run(drain())


def heard():
    return ' '.join(word['text'] for word in chat.postprocess_words.call_args.args[0])


def paid_seconds(recogniser):
    """Sound counted as sent to a paid recogniser that then failed."""
    provider, endpoint = {
        'velma-2-stt-batch': ('modulate', 'stt'),
        'velma-2-language-detection-batch': ('modulate', 'lid'),
    }.get(recogniser, ('soniox', 'stt'))
    return VENDOR_AUDIO_SECONDS.labels(provider, endpoint, 'error')._value.get()


def assert_timeout(error):
    failure = failure_from_exception(error, provider='modulate')
    assert failure.error_code == 'stt_timeout' and failure.retryable


# What gets the sound, the language of the question, and what has to be set for it.
RECOGNISERS = {
    'velma-2-stt-batch': ('en', {}),
    'velma-2-language-detection-batch': ('multi', {}),
    '/v1/files': ('en', {}),
    '/v1/transcribe': (
        'en',
        {
            'STT_GPU_FLEET_OFF': 'false',
            'STT_PRERECORDED_MODEL': 'parakeet',
            'HOSTED_PARAKEET_API_URL': 'https://own.test',
        },
    ),
    '/v2/language': (
        'multi',
        {'HOSTED_LID_API_URL': 'https://own.test', 'STT_PRERECORDED_LANGUAGE_GATE_SHADOW': 'true'},
    ),
}


def prepare(world, monkeypatch, recogniser, failover='true'):
    if recogniser == '/v1/files':
        if failover == 'false':
            pytest.skip('Soniox is the failover')
        world.refusals['velma-2-stt-batch'] = 402
    language, needs = RECOGNISERS[recogniser]
    for name, value in {'PRERECORDED_SONIOX_FAILOVER_ENABLED': failover, **needs}.items():
        monkeypatch.setenv(name, value)
    return language


@pytest.mark.parametrize('failover', ['true', 'false'])
@pytest.mark.parametrize('ending', ['in time', 'too late'])
@pytest.mark.parametrize('recogniser', RECOGNISERS)
def test_a_request_still_connecting_at_the_end_sends_no_sound(world, monkeypatch, recogniser, ending, failover):
    language = prepare(world, monkeypatch, recogniser, failover)
    if ending == 'in time':
        assert isinstance(ask(world, language), Asked)
        assert len(world.bodies[recogniser]) == 1 and len(world.bodies[recogniser][0]) > 100_000
        assert world.largest <= 65_536
        return

    world.connecting = recogniser
    paid = paid_seconds(recogniser)
    assert_timeout(ask(world, language, ends_after=45))
    already, downloads = {name: len(bodies) for name, bodies in world.bodies.items()}, world.downloads

    world.connected.set()

    assert world.left.wait(10)
    assert world.bodies.pop(recogniser) == [b''], 'connected, stopped before the first byte, and not tried again'
    already.pop(recogniser, None)
    assert {name: len(bodies) for name, bodies in world.bodies.items() if name != 'deleted'} == already
    assert paid_seconds(recogniser) == paid
    assert world.downloads == downloads


@pytest.mark.parametrize('recogniser', RECOGNISERS)
def test_a_slow_request_gets_no_more_than_the_piece_it_has(world, monkeypatch, recogniser):
    language = prepare(world, monkeypatch, recogniser)
    world.sending = recogniser

    assert_timeout(ask(world, language, ends_after=45))
    downloads = world.downloads
    world.connected.set()

    assert world.left.wait(10)
    assert [len(body) <= 65_536 + 1000 for body in world.bodies[recogniser]] == [True]
    assert world.downloads == downloads


def test_an_accepted_job_is_asked_about_to_its_end_and_removed(world, monkeypatch):
    """Soniox refuses to remove a job that still runs, so the worker stays for it, as without the limit."""
    prepare(world, monkeypatch, '/v1/files')
    monkeypatch.setitem(ANSWERS, '/v1/transcriptions', {'id': JOB, 'status': 'processing'})

    assert_timeout(ask(world, ends_after=45))
    assert (world.polls, world.removals) == (1, [])
    world.connected.set()

    assert world.left.wait(10)
    assert world.polls == 3
    assert Counter(world.removals) == Counter(OWN)


@pytest.mark.parametrize('words', ['words', 'error'])
@pytest.mark.parametrize('slow', [0, 1, 4], ids=['its job', 'its file', 'an older job'])
def test_removals_after_the_last_second_do_not_take_the_words(world, monkeypatch, slow, words):
    """The words are there after 43 of the 45 seconds, and one removal then hangs for another 20."""
    prepare(world, monkeypatch, '/v1/files')
    soniox_batch._DEFERRED_CLEANUP.extend(OLD)
    if words == 'error':
        world.refusals['/transcript'] = 400
    world.connecting = '/transcript'
    removing, removed = threading.Event(), threading.Event()

    def removal(path):
        if len(world.removals) == slow + 1:
            removing.set()
            assert removed.wait(20)
        return 204

    world.removal = removal

    async def question():
        stream = chat.process_voice_message_segment_stream(world.clip, 'u', language='en', register_answer=Mock())
        first = asyncio.ensure_future(anext(stream))
        assert await asyncio.to_thread(world.hangs.wait, 20)
        await pass_seconds(43)
        world.connected.set()
        assert await asyncio.to_thread(removing.wait, 20)
        await pass_seconds(20)
        assert not first.done()
        removed.set()
        with pytest.raises(Asked if words == 'words' else TranscriptionFailure):
            await first

    run(question())
    assert Counter(world.removals) == Counter([*OWN, *('/v1' + path for path in OLD)])
    assert not soniox_batch._DEFERRED_CLEANUP


def test_a_phone_that_leaves_does_not_stop_the_removals(world, monkeypatch):
    prepare(world, monkeypatch, '/v1/files')
    world.connecting = '/transcript'

    async def question():
        stream = chat.process_voice_message_segment_stream(world.clip, 'u', language='en', register_answer=Mock())
        first = asyncio.ensure_future(anext(stream))
        assert await asyncio.to_thread(world.hangs.wait, 20)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first

    run(question())
    assert world.removals == []
    world.connected.set()
    assert world.left.wait(10)
    assert Counter(world.removals) == Counter(OWN)


def test_a_phone_that_leaves_ends_the_sound(world, monkeypatch):
    world.connecting = 'velma-2-stt-batch'

    async def question():
        stream = chat.process_voice_message_segment_stream(world.clip, 'u', language='en', register_answer=Mock())
        first = asyncio.ensure_future(anext(stream))
        assert await asyncio.to_thread(world.hangs.wait, 20)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        world.connected.set()
        assert await asyncio.to_thread(world.left.wait, 10)

    run(question())
    assert world.bodies == {'velma-2-stt-batch': [b'']}


def test_a_second_recogniser_is_inside_the_45_seconds(world):
    question = vendor_admission.StopSending(45)
    question.recognition_ended()
    assert question.ended_in_time
    question()
    assert not question.ended_in_time
    Clock.ahead = 45
    question.recognition_ended()
    assert not question.ended_in_time


def test_the_words_have_45_seconds():
    assert chat.VOICE_QUESTION_SECONDS == 45


def behind_a_busy_loop(world, hangs_at, seconds, language='en'):
    """The worker goes on after ``seconds`` while the loop is busy. The loop is free again a second after the end."""

    async def question():
        stream = chat.process_voice_message_segment_stream(world.clip, 'u', language=language, register_answer=Mock())
        first = asyncio.ensure_future(anext(stream))
        assert await asyncio.to_thread(world.hangs.wait, 20)
        Clock.ahead = seconds
        world.connected.set()
        assert world.left.wait(10)  # Holds the loop, not the worker.
        Clock.ahead = 46
        with pytest.raises(Exception) as raised:
            await first
        return raised.value

    world.connecting = hangs_at
    return run(question())


@pytest.mark.parametrize('recogniser', ['velma-2-stt-batch', '/transcript'])
def test_words_in_time_are_kept_when_the_server_is_busy(world, monkeypatch, recogniser):
    if recogniser == '/transcript':
        prepare(world, monkeypatch, '/v1/files')
    assert isinstance(behind_a_busy_loop(world, recogniser, 43), Asked)


@pytest.mark.parametrize('recogniser', RECOGNISERS)
def test_no_sound_leaves_late_when_the_server_is_busy(world, monkeypatch, recogniser):
    language = prepare(world, monkeypatch, recogniser)
    assert_timeout(behind_a_busy_loop(world, recogniser, 45, language))
    assert world.bodies[recogniser] == [b'']
    assert '/v1/transcriptions' not in world.bodies


def test_a_server_that_stops_lets_the_removals_end(world, monkeypatch):
    prepare(world, monkeypatch, '/v1/files')
    monkeypatch.setitem(ANSWERS, '/v1/transcriptions', {'id': JOB, 'status': 'processing'})

    async def question():
        stream = chat.process_voice_message_segment_stream(world.clip, 'u', language='en', register_answer=Mock())
        first = asyncio.ensure_future(anext(stream))
        assert await asyncio.to_thread(world.hangs.wait, 20)
        await pass_seconds(45)
        with pytest.raises(TimeoutError):
            await first
        stopping = asyncio.ensure_future(executors.drain_background_tasks())
        await asyncio.sleep(0.1)
        assert not stopping.done() and world.removals == []
        world.connected.set()
        await stopping
        assert Counter(world.removals) == Counter(OWN)

    run(question())


def test_an_error_before_the_work_starts_is_not_waited_for(world, monkeypatch):
    monkeypatch.setattr(chat, 'run_blocking', AsyncMock(side_effect=ExecutorSaturatedError('full')))
    assert isinstance(ask(world), ExecutorSaturatedError)


@pytest.mark.parametrize('code, words', [(200, 'in time'), (402, 'Hello')], ids=['as always', 'account refused'])
def test_words_in_time_are_kept(world, code, words):
    world.refusals['velma-2-stt-batch'] = code

    error = ask(world)

    assert isinstance(error, Asked) and heard().lower() == words.lower()
    assert len(world.bodies['velma-2-stt-batch']) == 1
    assert len(world.bodies.get('/v1/transcriptions', [])) == (code == 402)


@pytest.mark.parametrize('language, fail_fast', [('en', 'true'), ('en', 'false'), ('multi', 'true')])
@pytest.mark.parametrize('stuck', ['queue', 'staging', 'speech check'])
def test_the_question_ends_on_time_whatever_step_is_stuck(world, monkeypatch, stuck, language, fail_fast):
    """And the worker does not start any step after the stuck one."""
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', fail_fast)
    workers = sync_executor._max_workers if stuck == 'queue' else 0
    busy = [sync_executor.submit(world.hang) for _ in range(workers)]
    if stuck == 'staging':
        world.stage.side_effect = lambda path, uid: world.hang() and ('https://signed.test/audio', None)
    if stuck == 'speech check':
        world.speech_check.side_effect = lambda path, provider: not world.hang()

    assert_timeout(ask(world, language, ends_after=45))
    world.connected.set()
    assert all(job.result(5) for job in busy)
    if stuck == 'queue':
        sync_executor.submit(int).result(5)
    else:
        assert world.left.wait(10)
    assert (world.stage.called, world.speech_check.called) == (stuck != 'queue', stuck == 'speech check')
    assert world.bodies == {} and world.downloads == 0


def test_a_question_that_ended_in_the_queue_is_not_uploaded(world):
    question = vendor_admission.StopSending(45)
    Clock.ahead = 45
    with vendor_admission.attempt(None, dispatch_check=question), pytest.raises(SourceUnavailable):
        chat.transcribe_voice_message_segment(world.clip, 'u', 'en')
    assert not world.stage.called and not question.ended_in_time


def body(dispatch, pieces):
    class Pieces(httpx.SyncByteStream):
        def __iter__(self):
            yield from pieces

    request = httpx.Request('POST', 'https://vendor.test', stream=Pieces())
    next(dispatch.sync_auth_flow(request))
    return iter(request.stream)


def test_the_end_is_checked_before_every_piece():
    nobody_waits = vendor_admission.StopSending()
    with vendor_admission.attempt(None, dispatch_check=nobody_waits):
        some, none, new = (vendor_admission.AudioDispatch() for _ in range(3))
    sending, connecting = body(some, [b'one', b'two']), body(none, [b'one', b'two'])
    assert next(sending) == b'one'

    nobody_waits.set()

    for pieces in (sending, connecting):
        with pytest.raises(SourceUnavailable) as stopped:
            next(pieces)
    assert not some.refused(stopped.value), 'a part of it left, so it may be billed'
    assert none.refused(stopped.value), 'nothing left, so nothing is billed'
    with pytest.raises(SourceUnavailable):
        body(new, [b'one'])


def test_requests_that_nobody_waits_for_stay_as_they_are():
    assert vendor_admission.own_client_options() == {}
    with vendor_admission.attempt(None, dispatch_check=lambda billable: pytest.fail('a batch check')):
        assert vendor_admission.own_client_options() == {}
        sent = httpx.Request('POST', 'https://vendor.test', content=b'sound')
    before = sent.stream
    with vendor_admission.attempt(None, dispatch_check=lambda billable: None):
        next(vendor_admission.AudioDispatch().sync_auth_flow(sent))
    assert sent.stream is before
