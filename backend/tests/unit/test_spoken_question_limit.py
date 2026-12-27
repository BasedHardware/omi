"""A spoken question waits a short time for the recogniser, then Soniox takes the same clip."""

import wave
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from utils import chat
from utils.stt import pre_recorded, spoken_question
from utils.stt.outcomes import TranscriptionFailure
from utils.stt.prerecorded_deadline import verification_deadline
from utils.stt.soniox_batch import SonioxBatchError

WORDS = [{'timestamp': [0.0, 1.0], 'speaker': 'SPEAKER_00', 'text': 'recovered'}]


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / 'question.wav'
    with wave.open(str(path), 'wb') as writer:
        writer.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        writer.writeframes(b'\x01\x00' * 20 * 16000)
    return str(path)


@pytest.fixture(autouse=True)
def spare(monkeypatch):
    monkeypatch.delenv('PRERECORDED_SONIOX_FAILOVER_ENABLED', raising=False)
    monkeypatch.setattr(spoken_question.time, 'monotonic', lambda: 100.0)
    spare = SimpleNamespace(soniox=Mock(return_value=(WORDS, 'en')), fallback=Mock(), burn=Mock())
    monkeypatch.setattr(spoken_question, 'soniox_transcribe', spare.soniox)
    monkeypatch.setattr(spoken_question, 'record_fallback', spare.fallback)
    monkeypatch.setattr(spoken_question, 'record_vendor_burn', spare.burn)
    return spare


def hung():
    error = RuntimeError('Modulate transcription failed after 1 attempts')
    error.__cause__ = httpx.ReadTimeout('no answer')
    return error


def recogniser(*outcomes):
    """Gives each outcome in turn and remembers the limit it ran under."""
    limits = []

    def recognise():
        limits.append(verification_deadline.get())
        outcome = outcomes[len(limits) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    recognise.limits = limits
    return recognise


def ask(recognise, path, language='multi', return_language=False, return_provider=False):
    return spoken_question.recognise_question(
        recognise,
        path,
        provider='modulate',
        language=language,
        return_language=return_language,
        return_provider=return_provider,
    )


@pytest.mark.parametrize(
    'shape, expected',
    [
        ({}, WORDS),
        ({'return_language': True}, (WORDS, 'en')),
        ({'return_language': True, 'return_provider': True}, ((WORDS, 'en'), 'soniox', 'stt-async-v6')),
    ],
)
def test_soniox_takes_over_when_the_recogniser_hangs(clip, spare, shape, expected):
    recognise = recogniser(hung())

    assert ask(recognise, clip, **shape) == expected

    assert recognise.limits == [112.0]  # 9 seconds plus 0.15 for each of the 20 seconds of sound
    assert spare.soniox.call_args.kwargs['until'] == 120.0
    assert spare.fallback.call_args.kwargs['reason'] == 'timeout'
    assert spare.fallback.call_args.kwargs['outcome'] == 'recovered'
    spare.burn.assert_called_once_with('stt', 'ok', 20.0, provider='soniox')


@pytest.mark.parametrize('words', [WORDS, []])
def test_an_answer_in_time_is_kept(clip, spare, words):
    recognise = recogniser(words)

    assert ask(recognise, clip) == words

    assert len(recognise.limits) == 1
    spare.soniox.assert_not_called()
    spare.fallback.assert_not_called()


def test_the_question_is_not_lost_when_soniox_fails_too(clip, spare):
    recognise = recogniser(hung(), WORDS)
    spare.soniox.side_effect = SonioxBatchError('timeout', submitted=True)

    assert ask(recognise, clip) == WORDS

    assert recognise.limits == [112.0, None]
    assert spare.fallback.call_args.kwargs['outcome'] == 'exhausted'
    spare.burn.assert_called_once_with('stt', 'error', 20.0, provider='soniox')


def test_any_other_failure_goes_the_usual_way(clip, spare):
    recognise = recogniser(RuntimeError('bad gateway'), RuntimeError('bad gateway'))

    with pytest.raises(RuntimeError):
        ask(recognise, clip)

    assert recognise.limits == [112.0, None]
    spare.soniox.assert_not_called()


@pytest.mark.parametrize('case', ['switch off', 'language Soniox does not take', 'clip is gone'])
def test_no_limit_without_a_spare(clip, spare, monkeypatch, case):
    recognise = recogniser(WORDS)
    if case == 'switch off':
        monkeypatch.setenv('PRERECORDED_SONIOX_FAILOVER_ENABLED', 'false')

    path = '/nowhere/question.wav' if case == 'clip is gone' else clip
    assert ask(recognise, path, language='xx' if case.startswith('language') else 'en') == WORDS

    assert recognise.limits == [None]


def test_a_hanging_modulate_request_ends_at_the_limit(clip, spare, monkeypatch):
    """From the voice message down to the request itself: the request's own timeouts fit the limit."""
    timeouts = []

    def hang(request):
        timeouts.append(request.extensions['timeout'])
        raise httpx.ReadTimeout('no answer', request=request)

    client = httpx.Client
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-test-key')
    monkeypatch.setattr(pre_recorded.httpx, 'Client', lambda **kw: client(transport=httpx.MockTransport(hang), **kw))
    monkeypatch.setattr(chat, 'get_prerecorded_service', lambda language: ('modulate', 'en', 'velma-2'))
    monkeypatch.setattr(
        chat, 'prerecorded', lambda url, **kw: pre_recorded.modulate_prerecorded_from_bytes(b'RIFF', diarize=False)
    )

    assert chat._transcribe_voice_message_url('https://signed.test/audio', clip, 'en') == ('Recovered', 'en')

    assert len(timeouts) == 1
    assert sum(timeouts[0].values()) == pytest.approx(12.0)


def test_a_refusal_still_reaches_the_caller(clip, spare, monkeypatch):
    monkeypatch.setattr(chat, 'get_prerecorded_service', lambda language: ('modulate', 'en', 'velma-2'))
    monkeypatch.setattr(chat, 'prerecorded', Mock(side_effect=RuntimeError('refused')))

    with pytest.raises(TranscriptionFailure):
        chat._transcribe_voice_message_url('https://signed.test/audio', clip, 'en')
