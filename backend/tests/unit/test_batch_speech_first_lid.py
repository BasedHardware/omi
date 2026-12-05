"""Speech-first language ID: probes hear a unit's speech, and a unit without speech is never probed.

Covers the ``speech_first_lid`` experiment at batch intake (``intake._classify_unit``), the legacy sync file
route (``batch_language.resolve_file``), the GPU worker's acceptance of the frozen ``no_speech`` proof, and
the two kill-switched helpers in the same change (learned-profile evidence and subtitle-credit phrases).
"""

import io
import wave
from unittest.mock import Mock

import pytest
from prometheus_client import REGISTRY

from config import reliability_experiments
from diarizer.batch_pipeline_models import stt_language
from tests.unit.test_batch_admission_language import SPEECH, speaking
from tests.unit.test_batch_language_decision_reuse import (
    COLLECTION,
    DOC_ID,
    FakeFirestore,
    JA,
    defaults,  # noqa: F401  (autouse fixture: the batch language switches at their defaults)
    per_unit_upload,
    proofs,
    store_for,
    stored,
)
from tests.unit.test_batch_language_eligibility import upload
from utils.stt import batch_language, phantom_phrases, pre_recorded
from utils.stt.batch_language import LanguageDecision, silent_decision

PACKED = b'synthetic-packed-speech-wav'
EN = LanguageDecision('en', 0.99, 'audio_lid', 6.0)


def speech_first(monkeypatch, on=True):
    if on:
        monkeypatch.setenv(reliability_experiments.ENV, reliability_experiments.SPEECH_FIRST_LID_FLAG_KEY)
    else:
        monkeypatch.delenv(reliability_experiments.ENV, raising=False)


def scan(monkeypatch, *results):
    """``speech_probe`` answers in order; an Exception instance raises."""

    def answer(*_args, **_kwargs):
        result = next(answers)
        if isinstance(result, Exception):
            raise result
        return result

    answers = iter(results)
    probe = Mock(side_effect=answer)
    monkeypatch.setattr(batch_language, 'speech_probe', probe)
    return probe


def probes(outcome, surface='batch'):
    return (
        REGISTRY.get_sample_value('omi_batch_pipeline_speech_probe_total', {'surface': surface, 'outcome': outcome})
        or 0.0
    )


# Batch intake, per-unit route


@pytest.mark.asyncio
async def test_off_the_raw_unit_is_probed_and_vad_never_runs(monkeypatch):
    speech_first(monkeypatch, on=False)
    vad = scan(monkeypatch)
    _, probe, contexts = await per_unit_upload(monkeypatch, FakeFirestore(), [EN])
    assert not vad.called and probe.call_count == 1 and probe.call_args.args[1] != PACKED
    assert proofs(contexts)[0]['stt_language_evidence'] == 'audio_lid'


@pytest.mark.asyncio
async def test_a_unit_with_speech_is_probed_on_its_packed_speech(monkeypatch):
    speech_first(monkeypatch)
    vad = scan(monkeypatch, (PACKED, 12.0))
    _, probe, contexts = await per_unit_upload(monkeypatch, FakeFirestore(), [EN])
    assert vad.call_count == 1 and vad.call_args.kwargs == {'surface': 'batch'}
    assert probe.call_count == 1 and probe.call_args.args[1] == PACKED
    assert proofs(contexts)[0]['stt_language'] == 'en'


@pytest.mark.asyncio
async def test_a_silent_unit_is_frozen_without_a_probe_and_never_remembered(monkeypatch):
    speech_first(monkeypatch)
    scan(monkeypatch, (None, 0.0))
    db = FakeFirestore()
    _, probe, contexts = await per_unit_upload(monkeypatch, db, [JA])
    assert not probe.called and db.writes == []
    assert proofs(contexts) == [
        {
            'stt_language': 'en',
            'stt_language_evidence': 'no_speech',
            'stt_language_confidence': 1.0,
            'stt_language_probe_seconds': 0.0,
        }
    ]


@pytest.mark.asyncio
async def test_silence_after_speech_does_not_reuse_or_spread_the_speech_answer(monkeypatch):
    speech_first(monkeypatch)
    scan(monkeypatch, (None, 0.0), (PACKED, 20.0), (None, 0.0))
    db = FakeFirestore()
    _, probe, contexts = await per_unit_upload(monkeypatch, db, [JA], unit_count=3)
    # Only the speech unit is probed. Its multilingual answer is remembered, but a later silent unit is still
    # decided silent rather than inheriting it.
    assert probe.call_count == 1 and probe.call_args.args[1] == PACKED and db.writes
    assert [(p['stt_language'], p['stt_language_evidence']) for p in proofs(contexts)] == [
        ('en', 'no_speech'),
        ('ja', 'audio_lid'),
        ('en', 'no_speech'),
    ]


@pytest.mark.asyncio
async def test_a_conversation_remembered_multilingual_does_not_send_its_silent_units_to_a_vendor(monkeypatch):
    speech_first(monkeypatch)
    scan(monkeypatch, (None, 0.0), (PACKED, 8.0))
    db = FakeFirestore()
    db.docs[COLLECTION, DOC_ID] = stored()
    _, probe, contexts = await per_unit_upload(monkeypatch, db, [], unit_count=2)
    # The silent unit is frozen to English; the speech unit reuses the remembered answer without a probe.
    assert not probe.called
    assert [(p['stt_language'], p['stt_language_evidence']) for p in proofs(contexts)] == [
        ('en', 'no_speech'),
        ('ja', 'audio_lid'),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('result', [RuntimeError('vad'), (None, None)], ids=['vad_failure', 'unscanned'])
async def test_a_vad_failure_or_an_undecided_scan_keeps_the_raw_probe(monkeypatch, result):
    speech_first(monkeypatch)
    scan(monkeypatch, result)
    _, probe, contexts = await per_unit_upload(monkeypatch, FakeFirestore(), [EN])
    assert probe.call_count == 1 and probe.call_args.args[1] != PACKED
    assert proofs(contexts)[0]['stt_language_evidence'] == 'audio_lid'


# Batch intake, sampled route (its own VAD already ran)


@pytest.mark.asyncio
async def test_sampled_silent_unit_is_decided_without_a_probe_and_speech_is_not_rescanned(monkeypatch):
    speech_first(monkeypatch)
    vad = scan(monkeypatch)
    speaking(monkeypatch, None, SPEECH)
    db = FakeFirestore()
    response, staged, probe = await upload(
        monkeypatch,
        user_language='en',
        conversation_language='und',
        mode='on',
        unit_count=2,
        store=store_for(db),
        decision=EN,
    )
    assert response.status_code == 503 and len(staged) == 1
    assert not vad.called and probe.call_count == 1 and probe.call_args.args[1] == SPEECH and db.writes == []


@pytest.mark.asyncio
async def test_a_unit_with_under_a_second_of_speech_keeps_the_raw_probe(monkeypatch):
    # Parakeet's empty answer for it would still start empty-ASR vendor recovery (SCA-6889), so it is not
    # decided silent; today's raw probe decides it.
    speech_first(monkeypatch)
    scan(monkeypatch, (None, 0.5))
    _, probe, contexts = await per_unit_upload(monkeypatch, FakeFirestore(), [EN])
    assert probe.call_count == 1 and probe.call_args.args[1] != PACKED
    assert proofs(contexts)[0]['stt_language_evidence'] == 'audio_lid'


@pytest.mark.asyncio
async def test_sampled_unit_with_any_speech_keeps_its_probe(monkeypatch):
    speech_first(monkeypatch)
    vad = scan(monkeypatch)
    speaking(monkeypatch, pcm_wav(0.5), SPEECH)
    response, staged, probe = await upload(
        monkeypatch, user_language='en', conversation_language='und', mode='on', unit_count=2, decision=EN
    )
    assert response.status_code == 503 and len(staged) == 1 and probe.call_count == 2 and not vad.called


@pytest.mark.asyncio
async def test_a_declared_language_that_is_never_probed_pays_no_scan(monkeypatch):
    speech_first(monkeypatch)
    vad = scan(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch, user_language='en', single=True, conversation_language='en', mode='dark'
    )
    assert not vad.called


# Legacy sync file route


def wav_file(tmp_path, seconds=2):
    path = tmp_path / 'segment.wav'
    with wave.open(str(path), 'wb') as target:
        target.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        target.writeframes(b'\x01\x00' * 16000 * seconds)
    return path


def selector(language):
    return ('modulate' if language in ('multi', 'und') else 'parakeet', language, 'model')


@pytest.fixture
def guarded(monkeypatch):
    monkeypatch.delenv('STT_PRERECORDED_LANGUAGE_GUARD_ENABLED', raising=False)
    assert batch_language.language_guard_enabled()


def test_sync_file_without_speech_goes_to_parakeet_without_a_probe(monkeypatch, tmp_path, guarded):
    speech_first(monkeypatch)
    scan(monkeypatch, (None, 0.3))
    probe = Mock(return_value=JA)
    monkeypatch.setattr(batch_language, 'resolve_language', probe)
    provider = batch_language.resolve_file('multi', wav_file(tmp_path), selector=selector, uid='synthetic-owner')
    assert not probe.called and provider[0] == 'parakeet'


def test_sync_file_with_speech_probes_the_packed_speech(monkeypatch, tmp_path, guarded):
    speech_first(monkeypatch)
    scan(monkeypatch, (PACKED, 9.0))
    probe = Mock(return_value=EN)
    monkeypatch.setattr(batch_language, 'resolve_language', probe)
    batch_language.resolve_file('multi', wav_file(tmp_path), selector=selector, uid='synthetic-owner')
    assert probe.call_count == 1 and probe.call_args.args[1] == PACKED


def test_sync_file_off_or_without_an_owner_probes_the_raw_audio(monkeypatch, tmp_path, guarded):
    speech_first(monkeypatch, on=False)
    vad = scan(monkeypatch)
    probe = Mock(return_value=EN)
    monkeypatch.setattr(batch_language, 'resolve_language', probe)
    batch_language.resolve_file('multi', wav_file(tmp_path), selector=selector, uid='synthetic-owner')
    batch_language.resolve_file('multi', wav_file(tmp_path), selector=selector)
    assert not vad.called and probe.call_count == 2 and probe.call_args.args[1] != PACKED


# The scan itself


def pcm_wav(seconds):
    output = io.BytesIO()
    with wave.open(output, 'wb') as target:
        target.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        target.writeframes(b'\x01\x00' * int(16000 * seconds))
    return output.getvalue()


def spans(monkeypatch, *found):
    from utils.stt import local_vad

    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda pcm: list(found))


def test_speech_probe_packs_speech_and_caps_it_at_the_probe_length(monkeypatch):
    spans(monkeypatch, {'start': 1.0, 'end': 21.0}, {'start': 25.0, 'end': 45.0})
    before = probes('speech')
    speech, seconds = batch_language.speech_probe(pcm_wav(60), surface='batch')
    with wave.open(io.BytesIO(speech), 'rb') as source:
        assert source.getnframes() == batch_language.MAX_PROBE_SECONDS * 16000
    assert seconds == 40.0 and probes('speech') == before + 1


def test_speech_probe_under_a_second_is_sub_second_and_none_is_silent(monkeypatch):
    spans(monkeypatch, {'start': 3.0, 'end': 3.6})
    before = probes('sub_second'), probes('silent')
    assert batch_language.speech_probe(pcm_wav(60), surface='batch') == (None, pytest.approx(0.6))
    spans(monkeypatch)
    assert batch_language.speech_probe(pcm_wav(60), surface='batch') == (None, 0.0)
    assert (probes('sub_second'), probes('silent')) == (before[0] + 1, before[1] + 1)


def test_speech_probe_cannot_call_a_long_unit_silent_from_its_scan(monkeypatch):
    spans(monkeypatch)
    long_unit = pcm_wav(batch_language.SPEECH_SCAN_SECONDS + 1)
    assert batch_language.speech_probe(long_unit, surface='batch') == (None, None)


def test_speech_probe_skips_audio_it_cannot_scan():
    output = io.BytesIO()
    with wave.open(output, 'wb') as target:
        target.setparams((2, 2, 16000, 0, 'NONE', 'not compressed'))
        target.writeframes(b'\x00' * 64)
    assert batch_language.speech_probe(output.getvalue(), surface='batch') == (None, None)


@pytest.mark.parametrize(
    ('declared', 'language'), [('de', 'de'), ('en', 'en'), ('ja', 'en'), ('multi', 'en'), (None, 'en'), ('', 'en')]
)
def test_silent_decision_keeps_a_parakeet_declaration_else_english(declared, language):
    decision = silent_decision(declared, 0.5)
    assert (decision.language, decision.evidence, decision.parakeet_safe) == (language, 'no_speech', True)


# The GPU worker's view of the frozen proof


@pytest.mark.parametrize(('evidence', 'accepted'), [('no_speech', True), ('audio_lid', True), ('guess', False)])
def test_worker_accepts_a_no_speech_proof_for_a_supported_language(evidence, accepted):
    context = {'stt_language': 'en', 'stt_language_evidence': evidence, 'stt_language_confidence': 1.0}
    assert stt_language(context, duration_seconds=60.0) == ('en' if accepted else None)


# Subtitle-credit phrases


@pytest.mark.parametrize(
    'text',
    [
        'Norsk teksting av Nicolai Winther',
        'Terima kasih telah menonton!',
        'Субтитры сделал DimaTorzok',
        'Thank you for watching.',
        'ご視聴ありがとうございました',
        'Продолжение следует...',
        'Subtitles by the Amara.org community',
    ],
)
def test_a_credit_alone_is_dropped(text):
    assert phantom_phrases.strip_credit_phrases(text) == ''


@pytest.mark.parametrize(
    'text',
    [
        'We should ship the fix tomorrow.',
        '我们明天再讨论这个问题',
        '今日は会議があります',
        'Я посмотрю это завтра',
        'I was watching the game and thanking everyone',
    ],
)
def test_real_speech_in_any_script_is_kept(text):
    assert phantom_phrases.strip_credit_phrases(text) == text


@pytest.mark.parametrize(
    'text',
    [
        'I want to thank you for watching my kids last night.',
        'Thanks for watching the shop while I was away',
        '字幕制作会社に連絡した',
        'Please subscribe to the channel I told you about and then call me',
    ],
)
def test_a_credit_phrase_inside_a_sentence_is_speech(text):
    assert phantom_phrases.strip_credit_phrases(text) == text


@pytest.mark.parametrize('text', ['字幕由阿木提供', '字幕制作：张三'])
def test_chinese_subtitle_credits_are_dropped(text):
    assert phantom_phrases.strip_credit_phrases(text) == ''


def test_a_credit_inside_speech_removes_only_the_credit():
    text = 'Okay that is the plan. Thanks for watching! Talk to you later.'
    assert phantom_phrases.strip_credit_phrases(text) == 'Okay that is the plan. Talk to you later.'


def test_credit_filter_kill_switch_keeps_vendor_text(monkeypatch):
    monkeypatch.setenv(phantom_phrases.FILTER_ENV, 'false')
    assert phantom_phrases.strip_credit_phrases('Thanks for watching!') == 'Thanks for watching!'


def utterance(text, start=0.0):
    return {'text': text, 'start_ms': int(start * 1000), 'duration_ms': 2000, 'language': 'nb-NO', 'speaker': 1}


def velma(*utterances):
    return {'text': ' '.join(u['text'] for u in utterances), 'duration_ms': 60000, 'utterances': list(utterances)}


def test_modulate_words_drop_a_credit_only_utterance_and_keep_speech():
    words, language = pre_recorded.modulate_batch_words(
        velma(utterance('Norsk teksting av Nicolai Winther'), utterance('Can you send me the report', 3.0)), True, None
    )
    assert [word['text'] for word in words] == ['Can you send me the report']


def test_modulate_file_of_only_credits_is_empty_not_an_error():
    assert pre_recorded.modulate_batch_words(velma(utterance('Thanks for watching!')), True, None)[0] == []
