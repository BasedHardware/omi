"""An unsampled upload with a nearly silent start is classified on its speech, not on its first 30 seconds.

The speech check is the real Silero model; the language probe is a fake that, like the vendor's, hears Japanese in
near-silence.
"""

import io
from pathlib import Path
from unittest.mock import AsyncMock, Mock
import wave

import numpy as np
import pytest

from tests.unit.test_batch_language_eligibility import admitted, upload
from utils import funded_processing, stt_cap_dispatch
from utils.batch_pipeline import intake_language
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline.language_decision_reuse import ConversationLanguageMemo
from utils.stt.batch_language import LanguageDecision

RATE = 16000
PUBLIC_SPEECH = Path(__file__).parents[2] / 'testing/pipeline_lab/speakers/fixtures/public-libri/conversations'
MULTILINGUAL_PROFILE = [{'en': 20, 'ja': 30}, {'ja': 40}]


@pytest.fixture(autouse=True)
def funded(monkeypatch):
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda *_: True)
    monkeypatch.setattr(stt_cap_dispatch, 'sync_allowed', lambda *a, **k: True)
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'true')


def quiet(seconds):
    return (np.random.default_rng(3).standard_normal(int(seconds * RATE)) * 10).astype('<i2').tobytes()


def speech(seconds):
    with wave.open(str(PUBLIC_SPEECH / 'owner_absent/audio.wav'), 'rb') as source:
        assert source.getparams()[:3] == (1, 2, RATE)
        return source.readframes(int(seconds * RATE))


def loudness(wav):
    with wave.open(io.BytesIO(wav), 'rb') as source:
        return float(np.abs(np.frombuffer(source.readframes(30 * RATE), '<i2')).mean())


def hears_japanese_in_quiet(_language, wav, **_kwargs):
    return LanguageDecision('ja' if loudness(wav) < 100 else 'en', 0.99, 'audio_lid', 30.0)


async def multi_upload(monkeypatch, pcm, *, decision=hears_japanese_in_quiet, language='en', **kwargs):
    """A multilingual-profile owner without legacy sync: the upload is admitted unsampled as 'multi'."""
    response, staged, probe = await upload(
        monkeypatch,
        user_language=language,
        conversation_language=language,
        mode='dark',
        profile=MULTILINGUAL_PROFILE,
        pcm=pcm,
        decision=decision,
        **kwargs,
    )
    # The recording is stored whole whatever the language says.
    assert admitted(response, staged) and staged[0].duration_seconds == len(pcm) / (2 * RATE)
    return probe


@pytest.mark.asyncio
async def test_a_quiet_start_does_not_name_the_language_of_the_speech_after_it(monkeypatch):
    probe = await multi_upload(monkeypatch, quiet(35) + speech(8))
    assert probe.staged_context['stt_language'] == 'en'
    assert probe.call_count == 1 and probe.call_args.args[0] == 'multi'


@pytest.mark.asyncio
async def test_real_speech_in_another_language_keeps_its_own_answer(monkeypatch):
    said = LanguageDecision('ja', 0.99, 'audio_lid', 8.0)
    probe = await multi_upload(monkeypatch, quiet(35) + speech(8), decision=said)
    assert probe.staged_context['stt_language'] == 'ja'


@pytest.mark.asyncio
async def test_too_little_speech_uses_the_persons_own_language_without_a_probe(monkeypatch):
    probe = await multi_upload(monkeypatch, quiet(35))
    assert probe.staged_context['stt_language'] == 'en'
    assert probe.staged_context['stt_language_evidence'] == 'declared'
    probe.assert_not_called()


@pytest.mark.asyncio
async def test_without_a_language_of_their_own_the_whole_unit_is_probed_but_not_remembered(monkeypatch):
    remembered = AsyncMock()
    monkeypatch.setattr(ConversationLanguageMemo, 'remember', lambda memo, *_: remembered(memo.enabled))
    probe = await multi_upload(monkeypatch, quiet(35), language='multi')
    assert probe.staged_context['stt_language'] == 'ja'
    assert loudness(probe.call_args.args[1]) < 100
    remembered.assert_awaited_once_with(False)


@pytest.mark.asyncio
async def test_a_failed_speech_check_falls_back_to_the_whole_unit(monkeypatch):
    fallback = Mock()
    monkeypatch.setattr(intake_language, 'record_fallback', fallback)
    monkeypatch.setattr(intake_language, 'leading_speech', Mock(side_effect=RuntimeError('synthetic VAD failure')))
    probe = await multi_upload(monkeypatch, quiet(35) + speech(8))
    assert probe.staged_context['stt_language'] == 'ja'
    assert fallback.call_args.kwargs['reason'] == 'vad_failed'


def test_the_scan_stops_once_it_has_thirty_seconds_of_speech(monkeypatch):
    from utils.stt import local_vad

    scan = Mock(side_effect=lambda pcm: [{'start': 0.0, 'end': 20.0}])
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', scan)
    assert len(intake_language.leading_speech(audio_unit(0, quiet(300)).wav)) == 30 * 2 * RATE
    assert scan.call_count == 2
