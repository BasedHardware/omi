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

from config.prerecorded_language import language_class
from diarizer.batch_pipeline_models import stt_language
from tests.unit.test_batch_language_eligibility import admitted, upload
from utils import funded_processing, stt_cap_dispatch
from utils.batch_pipeline import intake_language
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline.language_decision_reuse import ConversationLanguageMemo
from utils.stt import batch_language
from utils.stt.batch_language import LanguageDecision
from utils.stt.language_gate import SelfVerdict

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
    probe.staged_item = staged[0]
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


def self_hosted(quiet_start, voice):
    """The self-hosted gate's answers as (language, P(supported)), or None while it is missing too."""

    def answer(probe, *, surface):
        with wave.open(io.BytesIO(probe), 'rb') as source:
            seconds = source.getnframes() / RATE
        heard = quiet_start if loudness(probe) < 100 else voice
        return None if heard is None else SelfVerdict(heard[0], heard[1], heard[1], seconds)

    return answer


SURE, UNSURE = ('en', 0.99), ('en', 0.6)
UNAVAILABLE = LanguageDecision('und', 0.0, 'unavailable')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,quiet_start,voice,read',
    [
        (0, UNSURE, SURE, 'en'),
        (0, UNSURE, UNSURE, 'und'),
        (0, None, None, 'und'),
        (35, UNSURE, SURE, 'und'),
        (35, SURE, SURE, 'en'),
        (35, UNSURE, UNSURE, 'und'),
        (35, None, None, 'und'),
    ],
)
async def test_the_worker_can_read_what_intake_froze_while_the_vendor_is_down(
    monkeypatch, start, quiet_start, voice, read
):
    """Real resolver and real worker reader. 'und' leaves for the multilingual lane, which waits for a vendor."""
    down = Mock(side_effect=lambda *_a, outcome_sink, **_k: outcome_sink.append('http_5xx') or UNAVAILABLE)
    monkeypatch.setattr(batch_language, 'detect', down)
    monkeypatch.setattr(batch_language.language_gate, 'self_detect', self_hosted(quiet_start, voice))
    pcm = (quiet(start) if start else b'') + speech(8)
    probe = await multi_upload(monkeypatch, pcm, decision=batch_language.resolve_language)
    item, context = probe.staged_item, probe.staged_context
    frozen = stt_language(
        context,
        duration_seconds=item.duration_seconds,
        expected_owner_id=item.owner_id,
        expected_segment_id=item.segment_id,
    )
    assert frozen == context['stt_language'] == read
    if read == 'en':
        assert context['stt_language_evidence'] == 'self_lid'
        assert context['stt_language_probe_seconds'] == min(len(pcm) / (2 * RATE), 30)
    else:
        # Unknown is what sends a unit to the multilingual lane instead of the GPU worker that refuses it.
        assert language_class(read) == 'unknown' and context['stt_language_evidence'] == 'unavailable'


@pytest.mark.asyncio
async def test_a_vendor_back_for_the_second_question_does_not_name_the_quiet_start(monkeypatch):
    remembered = AsyncMock()
    monkeypatch.setattr(ConversationLanguageMemo, 'remember', lambda memo, *_: remembered(memo.enabled))
    answers = iter([LanguageDecision('en', 0.99, 'self_lid', 7.0), LanguageDecision('ja', 0.99, 'audio_lid', 30.0)])
    probe = await multi_upload(monkeypatch, quiet(35) + speech(8), decision=lambda *_a, **_k: next(answers))
    assert probe.call_count == 2 and probe.staged_context['stt_language'] == 'und'
    assert remembered.await_args.args == (False,)  # one bad moment never decides the conversation
