"""A voice note with almost no speech: no invented credit line reaches the composer, no real answer is lost.

The speech check is the real Silero model. Every supplier is a fake that answers with invented words.
"""

import io
import wave
from unittest.mock import Mock

import pytest

from testing.short_voice.clips import RATE, nothing_said, short_answers
from utils import chat
from utils.stt.allowance_session import Operation, current
from utils.stt.vad import linear16_speech_seconds

CREDIT = 'ご視聴ありがとうございました。'
OTHER = 'はい、そうです。'
SOUNDS = {clip.name: clip.pcm for clip in nothing_said()}
ANSWERS = {clip.name: clip.pcm for clip in short_answers()}
BLIPS = ['doing-the-dishes 1', 'dude-miaowing 1', 'running-tap blip']


def speech(pcm):
    return linear16_speech_seconds(pcm, sample_rate=RATE, channels=1)


@pytest.fixture(params=['multipart', 'linear16'])
def transcribe(request, monkeypatch, tmp_path):
    """Both ways a voice note arrives, with the supplier's answer in ``say.text`` and its calls in ``say.supplier``."""
    say = Mock(text=CREDIT)

    def supplier(*_args, **_kwargs):
        scope = current.get()
        if scope is not None and scope.reference is None:
            scope.reference = 'hold'
        return [{'timestamp': [0.0, 0.5], 'speaker': 'SPEAKER_00', 'text': say.text}], 'ja'

    say.supplier = Mock(side_effect=supplier)
    monkeypatch.setattr(chat, 'prerecorded', say.supplier)
    monkeypatch.setattr(chat, 'prerecorded_from_bytes', say.supplier)
    monkeypatch.setattr(chat, '_prepare_voice_message_url', lambda path, uid: ('https://invented.invalid/a.wav', None))
    monkeypatch.setattr(chat, 'schedule_syncing_temporal_file_deletion', lambda receipt: None)

    def run(pcm):
        if request.param == 'linear16':
            return chat.transcribe_pcm_bytes(pcm, 'invented', language='multi', sample_rate=RATE)[0]
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(pcm)
        path = tmp_path / 'note.wav'
        path.write_bytes(buffer.getvalue())
        return chat.transcribe_voice_message_segment(str(path), 'invented', 'multi')[0]

    say.run = run
    return say


@pytest.mark.parametrize('name', BLIPS)
@pytest.mark.parametrize('credit', [CREDIT, 'Thanks for watching!', 'Norsk teksting av Ola', 'Subtitles by Anna'])
def test_an_invented_credit_line_is_silence(transcribe, name, credit):
    transcribe.text = credit
    assert 0 < speech(SOUNDS[name]) < chat.CREDIT_LINE_MIN_SPEECH_SECONDS
    assert transcribe.run(SOUNDS[name]) is None


@pytest.mark.parametrize('already_open', [False, True])
def test_an_invented_credit_line_costs_nothing_and_keeps_an_earlier_clips_hold(transcribe, monkeypatch, already_open):
    scope = Operation('invented', 'ptt', seconds=2)
    scope.reference = 'earlier clip' if already_open else None
    billed = Mock()
    monkeypatch.setattr(scope, 'billed', billed)
    token = current.set(scope)
    try:
        assert transcribe.run(SOUNDS['running-tap blip']) is None
    finally:
        current.reset(token)
    if already_open:
        billed.assert_not_called()
    else:
        billed.assert_called_once_with(0, daily_ptt=True)


def test_sounds_the_check_calls_silent_never_reach_a_supplier(transcribe):
    for name in ('digital silence', 'room noise', 'breathing', 'mains hum', 'keyboard', 'music'):
        assert transcribe.run(SOUNDS[name]) is None
    transcribe.supplier.assert_not_called()


# The answers in which the check hears least; every other one in the set has more speech than these.
FAINTEST = [
    'de-stopp far+noise',
    'de-stopp loud noise',
    'en-stop loud noise',
    'es-hola far',
    'es-si-whisper loud noise',
    'fr-bon far+noise',
    'fr-non-whisper near',
    'fr-non-whisper near+noise',
    'it-non far',
    'pl-tak far+noise',
    'ru-da far+noise',
    'ru-net-whisper near',
]


@pytest.mark.parametrize('name', FAINTEST)
def test_no_real_short_answer_is_lost(transcribe, name):
    """Down to a single window the answer reaches the supplier and its words come back: there is no minimum length."""
    assert 0 < speech(ANSWERS[name]) < chat.CREDIT_LINE_MIN_SPEECH_SECONDS
    transcribe.text = 'Stop'
    assert transcribe.run(ANSWERS[name]) == 'Stop'


def test_a_credit_line_that_was_spoken_is_kept(transcribe):
    transcribe.text = 'Thanks for watching!'
    assert transcribe.run(ANSWERS['en-yes near']) == 'Thanks for watching!'


@pytest.mark.parametrize('name', BLIPS)
def test_known_limit_other_invented_words_still_come_through(transcribe, name):
    """A clatter and a real answer in a loud room are both one window long, and a wrong word beats a lost one."""
    transcribe.text = OTHER
    assert transcribe.run(SOUNDS[name]) == OTHER
