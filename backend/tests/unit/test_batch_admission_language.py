"""New-custody language exclusion; existing receipts and the kill path stay intact."""

from copy import deepcopy
import hashlib
import io
import os
from types import SimpleNamespace
import wave
from unittest.mock import Mock

import pytest

from config.batch_pipeline_language import (
    admission_language_exclusion_enabled,
    admission_language_sample_enabled,
    batch_admission_language,
)
from config.policy import BatchUnitPolicy
from database.batch_pipeline_intake import admit
from tests.unit.test_batch_language_eligibility import admitted, upload
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils import funded_processing, stt_cap_dispatch
from utils.batch_pipeline import intake
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline.intake_outcome import IntakeRouteEvidence
from utils.batch_pipeline.repair_lineage import LANGUAGE_KEYS, LINEAGE_KEYS, recorded_lineage
from utils.sync import final_pass_rehome


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.delenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_LANGUAGE_ELIGIBILITY_ENABLED', raising=False)
    monkeypatch.delenv('STT_PRERECORDED_LANGUAGE_GUARD_ENABLED', raising=False)


@pytest.mark.asyncio
@pytest.mark.parametrize('language', [None, '', 'multi', 'auto', 'und', 'unknown', 'xx', 'ja', 'vi'])
@pytest.mark.parametrize('user_language', ['multi', 'auto', 'en'])
async def test_multilingual_unknown_or_unsupported_conversation_never_enters_custody(
    monkeypatch, language, user_language
):
    # Sampling off is the full exclusion; sampled admission is covered below.
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED', 'false')
    writer = Mock(side_effect=AssertionError('excluded upload wrote batch custody'))
    monkeypatch.setattr(intake, 'admit', writer)
    response, staged, probe = await upload(
        monkeypatch, user_language=user_language, conversation_language=language, mode='on'
    )
    assert response is None and not staged and not probe.called
    writer.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['draining', 'dark'])
@pytest.mark.parametrize(
    'user,conversation,single',
    [
        ('multi', None, False),
        ('multi', 'und', False),
        ('auto', 'xx', False),
        ('en', 'ja', False),
        ('multi', 'vi', False),
        ('ja', None, False),
        ('en', 'vi', True),
        ('multi', 'ko-KR', True),
    ],
)
async def test_excluded_languages_enter_batch_once_owner_legacy_is_retired(
    monkeypatch, mode, user, conversation, single
):
    # Legacy no longer takes new work for this owner, so exclusion would leave the upload with
    # neither lane; it enters batch custody instead (C8's provider route serves it).
    response, staged, _ = await upload(
        monkeypatch, user_language=user, conversation_language=conversation, single=single, mode=mode
    )
    assert admitted(response, staged)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['on', 'draining', 'dark'])
@pytest.mark.parametrize('language,expected', [('en', 'en'), (' EN-us ', 'en'), ('mt', 'mt'), ('uk', 'uk')])
@pytest.mark.parametrize('inherit', ['true', 'false'])
async def test_multilingual_supported_conversation_pins_the_input_language(
    monkeypatch, mode, language, expected, inherit
):
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED', inherit)
    response, staged, probe = await upload(
        monkeypatch, user_language='multi', conversation_language=language, mode=mode
    )
    assert admitted(response, staged)
    assert probe.call_args.args[0] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['on', 'draining', 'dark'])
async def test_supported_multilingual_upload_commits_real_batch_admission(monkeypatch, mode):
    store = MemoryStore()
    store.namespace = 'batch_pipeline_dev'
    # Synthetic staging has no GCS artifact reservation. Exercise the real
    # ownership, sibling, binding and scheduler transaction after that seam.
    monkeypatch.setattr(intake, 'admit', lambda *a, **k: admit(*a, **{**k, 'require_artifacts': False}))
    response, staged, probe = await upload(
        monkeypatch,
        user_language='multi',
        conversation_language='en',
        mode=mode,
        stop_after_staging=False,
        store=store,
    )
    assert response.status_code == 202 and len(staged) == 1
    assert probe.call_args.args[0] == 'en'
    assert store.rows['content', 'synthetic-owner/new']['dispatch_protocol'] == 'batch_v1'
    job = store.rows['jobs', staged[0].segment_id]
    assert job['projection_binding']['language'] == 'en'
    assert job['policy']['stt_route'] == 'parakeet'


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['on', 'draining', 'dark'])
async def test_single_supported_language_is_unchanged(monkeypatch, mode):
    response, staged, probe = await upload(monkeypatch, user_language='en-US', single=True, mode=mode)
    assert admitted(response, staged)
    assert probe.call_args.args[0] == 'en'


@pytest.mark.asyncio
@pytest.mark.parametrize('single', [False, True])
@pytest.mark.parametrize('user,conversation', [('ja', None), ('en', 'vi'), ('multi', 'ko-KR')])
@pytest.mark.parametrize('inherit', ['true', 'false'])
async def test_effective_unsupported_code_excluded_even_when_old_eligibility_is_off(
    monkeypatch, single, user, conversation, inherit
):
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED', inherit)
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_ELIGIBILITY_ENABLED', 'false')
    response, staged, probe = await upload(
        monkeypatch, user_language=user, conversation_language=conversation, single=single, mode='on'
    )
    assert response is None and not staged and not probe.called


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['on', 'draining', 'dark'])
async def test_supported_conversation_overrides_unsupported_user_preference(monkeypatch, mode):
    response, staged, probe = await upload(
        monkeypatch, user_language='ja', conversation_language='en', single=True, mode=mode
    )
    assert admitted(response, staged)
    assert probe.call_args.args[0] == 'en'


def decision(language, safe, confidence=0.99, evidence='audio_lid'):
    return SimpleNamespace(
        language=language, parakeet_safe=safe, evidence=evidence, confidence=confidence, probe_seconds=6.0
    )


SPEECH = b'synthetic-speech-probe-wav'


def speaking(monkeypatch, *results):
    """Strict-VAD speech windows per unit, in order (default: every unit has one speech window).

    A bytes result is a unit whose speech fits the vendor sample; pass a list for further windows.
    """
    windows = [[result] if isinstance(result, bytes) else result for result in results]
    probe = Mock(side_effect=windows) if results else Mock(return_value=[SPEECH])
    monkeypatch.setattr(intake, '_speech_windows', probe)
    return probe


def pcm_wav(seconds):
    body = io.BytesIO()
    with wave.open(body, 'wb') as target:
        target.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        target.writeframes(b'\x01\x00' * int(16000 * seconds))
    return body.getvalue()


def self_lid(monkeypatch, *languages):
    """The hosted self gate's top-1 per further window, in order; None is an unavailable gate."""
    from utils.stt import language_gate

    answers = iter(languages)

    def detect(probe, *, surface):
        assert surface == 'batch'
        language = next(answers)
        with wave.open(io.BytesIO(probe), 'rb') as source:
            seconds = source.getnframes() / 16000
        # A low P(supported) is the strict floor's refusal; the continuity check reads the top-1 only.
        return None if language is None else language_gate.SelfVerdict(language, 0.9, 0.4, seconds)

    gate = Mock(side_effect=detect)
    monkeypatch.setattr(language_gate, 'self_detect', gate)
    return gate


@pytest.mark.asyncio
@pytest.mark.parametrize('inherit', ['true', 'false'])
@pytest.mark.parametrize('user_language,conversation', [('en', None), ('multi', None), ('es', 'und'), ('en', '')])
async def test_unknown_multilingual_upload_admits_after_a_parakeet_safe_sample(
    monkeypatch, inherit, user_language, conversation
):
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED', inherit)
    speaking(monkeypatch)
    excluded = Mock()
    monkeypatch.setattr(intake, 'record_admission_exclusion', excluded)
    evidence = IntakeRouteEvidence()
    response, staged, probe = await upload(
        monkeypatch, user_language=user_language, conversation_language=conversation, mode='on', evidence=evidence
    )
    assert admitted(response, staged) and not evidence.language_excluded
    # The declared user language is never pinned: the unit's speech itself is classified, once.
    assert probe.call_count == 1 and probe.call_args.args[:2] == ('multi', SPEECH)
    assert probe.staged_context['stt_language'] == 'en'
    excluded.assert_not_called()


@pytest.mark.asyncio
async def test_silent_leading_unit_waits_unstaged_and_replays_first_after_a_speech_sample(monkeypatch):
    vad = speaking(monkeypatch, None, SPEECH)
    response, staged, probe = await upload(monkeypatch, user_language='en', mode='on', unit_count=2)
    assert admitted(response, staged) and vad.call_count == 2
    # The whole upload was classified first (the speech unit's probe); the silent unit was then
    # staged first, under its own index and its own per-unit LID, never the speech unit's language.
    assert probe.call_args_list[1].args[1] == SPEECH and probe.call_count == 2
    assert probe.call_args_list[0].args[1] != SPEECH
    assert staged[0].segment_id == hashlib.sha256(b'new:0').hexdigest()


async def _upload_all_units(monkeypatch, **kwargs):
    """Stage every unit (admission itself then fails closed); returns staged contexts in order."""
    contexts = []
    original = intake.with_context

    def capture(wav, context):
        contexts.append(context)
        return original(wav, context)

    monkeypatch.setattr(intake, 'with_context', capture)
    monkeypatch.setattr(intake, 'admit', Mock(side_effect=RuntimeError('stop before admission')))
    response, staged, probe = await upload(monkeypatch, mode='on', stop_after_staging=False, **kwargs)
    return response, staged, probe, contexts


@pytest.mark.asyncio
async def test_an_unsafe_later_unit_keeps_the_whole_upload_on_legacy_before_staging(monkeypatch):
    speaking(monkeypatch, SPEECH, SPEECH)
    answers = iter([decision('en', True), decision('ja', False)])
    response, staged, probe, contexts = await _upload_all_units(
        monkeypatch, user_language='en', unit_count=2, decision=lambda *a, **k: next(answers)
    )
    assert response is None and staged == [] and contexts == [] and probe.call_count == 2


@pytest.mark.asyncio
async def test_a_refused_silent_unit_probe_aborts_before_any_unit_is_staged(monkeypatch):
    # Consent resets between the speech unit's probe and the silent unit's own probe: the refusal
    # (retry, audio retained) surfaces in the pre-pass, before the approved speech unit is staged.
    monkeypatch.setattr(stt_cap_dispatch, 'sync_allowed', lambda *a, **k: True)
    consent = iter([True, False])
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda *_: next(consent, False))
    speaking(monkeypatch, SPEECH, None)

    def classify(*args, **kwargs):
        allowed = kwargs['before_probe']()
        return decision('en', True) if allowed else decision('und', False, 0.0)

    response, staged, probe, contexts = await _upload_all_units(
        monkeypatch, user_language='en', unit_count=2, decision=classify
    )
    assert response.status_code == 503 and staged == [] and contexts == [] and probe.call_count == 2


@pytest.mark.asyncio
async def test_each_speech_unit_keeps_its_own_language_and_a_silent_unit_never_inherits_one(monkeypatch):
    speaking(monkeypatch, SPEECH, None, SPEECH)
    # Every unit is probed in order in the pre-pass; the silent unit on its own audio.
    answers = iter([decision('en', True), decision('und', False, 0.0), decision('es', True)])
    response, staged, probe, contexts = await _upload_all_units(
        monkeypatch, user_language='en', unit_count=3, decision=lambda *a, **k: next(answers)
    )
    assert response.status_code == 503 and len(staged) == 3 and probe.call_count == 3
    # The silent unit keeps the unknown-language barrier for any speech the worker VAD finds.
    assert [context['stt_language'] for context in contexts] == ['en', 'und', 'es']


@pytest.mark.asyncio
async def test_admission_records_the_frozen_lineage_and_each_units_frozen_language(monkeypatch):
    # A later missing-input repair replays exactly these; it never re-derives them (lead 6d0246).
    speaking(monkeypatch, SPEECH, None)
    answers = iter([decision('en', True), decision('und', False, 0.0)])
    store = MemoryStore()
    store.namespace = 'batch_pipeline_test'
    _, staged, _, contexts = await _upload_all_units(
        monkeypatch, user_language='en', unit_count=2, decision=lambda *a, **k: next(answers), store=store
    )
    record = intake.admit.call_args.kwargs['intake']
    for context in contexts:  # exactly what admission froze into each staged unit
        assert recorded_lineage(record['repair_lineage']) == {key: context.get(key) for key in LINEAGE_KEYS}
    assert record['repair_languages'] == {
        work.segment_id: {key: context[key] for key in LANGUAGE_KEYS} for work, context in zip(staged, contexts)
    }
    assert [proof['stt_language'] for proof in record['repair_languages'].values()] == ['en', 'und']


@pytest.mark.asyncio
@pytest.mark.parametrize('single,expected', [(False, intake.SAMPLE_SCAN_SECONDS), (True, 7200.0)])
async def test_sampled_upload_decodes_units_no_longer_than_the_hold_bound(monkeypatch, single, expected):
    speaking(monkeypatch)
    bounds = []

    def decode_for_intake(paths, max_seconds, *args, **kwargs):
        bounds.append(max_seconds)
        yield audio_unit(100, b'\x01\x00' * 16000)

    monkeypatch.setattr(intake, 'decode_for_intake', decode_for_intake)
    monkeypatch.setattr(
        intake, 'provider_config', lambda: SimpleNamespace(pool_kind='dedicated_batch', max_unit_seconds=7200.0)
    )
    response, staged, _ = await upload(monkeypatch, user_language='en', single=single, mode='on')
    assert admitted(response, staged) and bounds == [expected]


@pytest.mark.asyncio
@pytest.mark.parametrize('vad', [[None], [RuntimeError('vad')], [None, None, None]])
async def test_silent_unclassifiable_or_over_bound_upload_keeps_legacy_without_a_probe(monkeypatch, vad):
    monkeypatch.setattr(intake, 'SAMPLE_SCAN_SECONDS', 2)
    speaking(monkeypatch, *vad)
    evidence = IntakeRouteEvidence()
    response, staged, probe = await upload(
        monkeypatch, user_language='en', mode='on', unit_count=len(vad), evidence=evidence
    )
    assert response is None and staged == [] and not probe.called and evidence.language_excluded


@pytest.mark.asyncio
async def test_sample_probe_is_authorized_as_the_unit_it_replays_as(monkeypatch):
    # No conversation id on the upload: the unit's derived chunk conversation must be the one
    # the sample's privacy guard checks, before any audio reaches the vendor.
    speaking(monkeypatch, None, SPEECH)
    guarded = []

    def classify(*args, **kwargs):
        guarded.append(kwargs['before_probe'].item)
        return decision('en', True)

    response, staged, _ = await upload(monkeypatch, user_language='en', mode='on', unit_count=2, decision=classify)
    assert admitted(response, staged)
    sampled_item = guarded[1]  # guarded[0] is the silent unit's own probe
    assert sampled_item.segment_id == hashlib.sha256(b'new:1').hexdigest()
    assert sampled_item.conversation_id and sampled_item.unit_kind == 'capture_span'
    replayed_speech_unit = intake.chunk_identity('synthetic-owner', 'omi', None, False, sampled_item.capture_at)
    assert sampled_item.conversation_id == replayed_speech_unit
    assert sampled_item.capture_at != staged[0].capture_at  # unit 1, not the held unit 0


@pytest.mark.asyncio
async def test_self_lid_sample_does_not_admit(monkeypatch):
    # Worker self-LID evidence is bound to the unit's first 30 s, which a speech sample is not.
    speaking(monkeypatch)
    response, staged, _ = await upload(
        monkeypatch, user_language='en', mode='on', decision=decision('en', True, evidence='self_lid')
    )
    assert response is None and staged == []


def test_speech_windows_cover_every_strict_speech_second_in_full_thirty_second_windows(monkeypatch):
    from utils.stt import local_vad

    # 70 s of speech: the vendor sample, then [30, 60) and a last full window over [40, 70).
    pcm = b''.join(second.to_bytes(2, 'little') * 16000 for second in range(90))
    body = io.BytesIO()
    with wave.open(body, 'wb') as target:
        target.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        target.writeframes(pcm)
    spans = [{'start': 1.0, 'end': 21.0}, {'start': 30.0, 'end': 80.0}]
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda pcm: spans)
    speech = pcm[1 * 32000 : 21 * 32000] + pcm[30 * 32000 : 80 * 32000]
    frames = []
    for window in intake._speech_windows(body.getvalue()):
        with wave.open(io.BytesIO(window), 'rb') as source:
            frames.append(source.readframes(source.getnframes()))
    assert frames == [speech[: 30 * 32000], speech[30 * 32000 : 60 * 32000], speech[40 * 32000 :]]
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda pcm: [{'start': 1.0, 'end': 26.0}])
    assert len(intake._speech_windows(body.getvalue())) == 1  # speech that fits the sample has no further window
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda pcm: [])
    assert intake._speech_windows(body.getvalue()) is None


# A multi-language owner whose live speech is mostly Mandarin (live STT labels it 'ja'); the app pins 'en'.
MANDARIN_PROFILE = [{'en': 4, 'ja': 21}, {'ja': 33}, {'en': 17, 'ja': 30}]


@pytest.mark.asyncio
async def test_multilingual_profile_en_pin_is_sampled_and_chinese_stays_on_legacy(monkeypatch):
    speaking(monkeypatch)
    evidence = IntakeRouteEvidence()
    response, staged, probe = await upload(
        monkeypatch,
        user_language='en',
        conversation_language='en',
        mode='on',
        profile=MANDARIN_PROFILE,
        decision=decision('zh', False),
        evidence=evidence,
    )
    assert response is None and staged == [] and evidence.language_excluded
    # The pin is not trusted: the speech itself is classified as 'multi'.
    assert probe.call_count == 1 and probe.call_args.args[:2] == ('multi', SPEECH)


@pytest.mark.asyncio
async def test_multilingual_profile_upload_logs_the_reclassification_the_readback_counts(monkeypatch, caplog):
    speaking(monkeypatch)
    with caplog.at_level('INFO', logger=intake.logger.name):
        await upload(
            monkeypatch,
            user_language='en',
            conversation_language='en',
            mode='on',
            profile=MANDARIN_PROFILE,
            decision=decision('zh', False),
        )
    lines = [r.getMessage() for r in caplog.records if 'outcome=reclassified' in r.getMessage()]
    assert lines == ['event=batch_admission_language outcome=reclassified reason=multilingual_profile']


@pytest.mark.asyncio
async def test_multilingual_profile_en_pin_admits_english_speech_after_the_sample(monkeypatch):
    speaking(monkeypatch, [SPEECH, pcm_wav(30)])
    gate = self_lid(monkeypatch, 'en')
    response, staged, probe = await upload(
        monkeypatch, user_language='en', conversation_language='en', mode='on', profile=MANDARIN_PROFILE
    )
    assert admitted(response, staged) and gate.call_count == 1
    assert probe.call_args.args[:2] == ('multi', SPEECH) and probe.staged_context['stt_language'] == 'en'


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['draining', 'dark'])
async def test_multilingual_profile_without_legacy_enters_batch_as_multi(monkeypatch, mode):
    vad = speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch, user_language='en', conversation_language='en', mode=mode, profile=MANDARIN_PROFILE
    )
    # No legacy to refuse to: admitted, but each unit is classified instead of inheriting the 'en' pin.
    assert admitted(response, staged) and vad.call_count == 0
    assert probe.call_args.args[0] == 'multi'


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['on', 'draining', 'dark'])
@pytest.mark.parametrize('switch, expected', [(None, 'multi'), ('false', 'en')])
async def test_existing_batch_owner_of_a_multilingual_profile_never_inherits_the_pin(
    monkeypatch, mode, switch, expected
):
    # A record-lane batch_sync_v1 owner skips admission; its units are still classified, not pinned 'en'.
    if switch is not None:
        monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', switch)
    vad = speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch,
        user_language='en',
        conversation_language='en',
        mode=mode,
        owner='batch_sync_v1',
        profile=MANDARIN_PROFILE,
    )
    assert admitted(response, staged) and vad.call_count == 0
    assert probe.call_args.args[0] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['on', 'draining', 'dark'])
@pytest.mark.parametrize('switch, route_language', [(None, 'multi'), ('false', 'en')])
async def test_inheritance_off_batch_owner_of_a_multilingual_profile_routes_as_multi(
    monkeypatch, mode, switch, route_language
):
    # With inheritance off the input is the multi-language preference either way; the route must not see the pin.
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED', 'false')
    if switch is not None:
        monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', switch)
    routes = []
    original = intake.select_route
    monkeypatch.setattr(
        intake, 'select_route', lambda language, **kw: routes.append(language) or original(language, **kw)
    )
    speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch,
        user_language='en',
        conversation_language='en',
        mode=mode,
        owner='batch_sync_v1',
        profile=MANDARIN_PROFILE,
    )
    assert admitted(response, staged) and probe.call_args.args[0] == 'multi'
    assert routes == [route_language]


@pytest.mark.asyncio
async def test_admission_exclusion_kill_switch_restores_the_pinned_input_for_a_profile(monkeypatch):
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'false')
    vad = speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch, user_language='en', conversation_language='en', mode='on', profile=MANDARIN_PROFILE
    )
    assert admitted(response, staged) and vad.call_count == 0 and probe.call_args.args[0] == 'en'


@pytest.mark.asyncio
async def test_multilingual_profile_with_sampling_off_stays_on_legacy(monkeypatch):
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED', 'false')
    excluded = Mock()
    monkeypatch.setattr(intake, 'record_admission_exclusion', excluded)
    evidence = IntakeRouteEvidence()
    response, staged, probe = await upload(
        monkeypatch,
        user_language='en',
        conversation_language='en',
        mode='on',
        profile=MANDARIN_PROFILE,
        evidence=evidence,
    )
    assert response is None and staged == [] and probe.call_count == 0 and evidence.language_excluded
    assert excluded.call_args.args[1] == 'unknown_multilingual_conversation'


@pytest.mark.asyncio
async def test_multilingual_profile_with_live_record_keeps_the_multi_escape_to_legacy(monkeypatch):
    # A live-record policy declines a 'multi' upload to legacy before sampling (pre-existing escape): Mandarin
    # still reaches multilingual STT, without a probe.
    speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch,
        user_language='en',
        conversation_language='en',
        mode='on',
        profile=MANDARIN_PROFILE,
        record_origin=True,
    )
    assert response is None and staged == [] and probe.call_count == 0


@pytest.mark.asyncio
async def test_multilingual_profile_kill_switch_trusts_the_pin_again(monkeypatch):
    monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'false')
    vad = speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch, user_language='en', conversation_language='en', mode='on', profile=MANDARIN_PROFILE
    )
    assert admitted(response, staged) and vad.call_count == 0 and probe.call_args.args[0] == 'en'


@pytest.mark.asyncio
@pytest.mark.parametrize('later', [['ja'], ['en', 'zh'], [None], ['und']])
async def test_unsupported_speech_after_the_vendor_sample_keeps_the_whole_upload_on_legacy(monkeypatch, later):
    # English in the unit's first 30 s of speech, then a language Parakeet cannot serve (or no
    # verdict): the unit would be frozen English and its later speech windows sent to Parakeet.
    speaking(monkeypatch, [SPEECH, *(pcm_wav(30) for _ in later)])
    gate = self_lid(monkeypatch, *later)
    evidence = IntakeRouteEvidence()
    response, staged, probe, contexts = await _upload_all_units(monkeypatch, user_language='en', evidence=evidence)
    assert response is None and staged == [] and contexts == [] and probe.call_count == 1
    assert gate.call_count == len(later) and evidence.language_excluded


@pytest.mark.asyncio
async def test_parakeet_languages_after_the_vendor_sample_admit_under_each_windows_own_authority(monkeypatch):
    speaking(monkeypatch, [SPEECH, pcm_wav(30), pcm_wav(30)], SPEECH)
    gate = self_lid(monkeypatch, 'en', 'es')
    monkeypatch.setattr(stt_cap_dispatch, 'sync_allowed', lambda *a, **k: True)
    consent = Mock(return_value=True)
    monkeypatch.setattr(funded_processing, 'consent_allows', consent)
    response, staged, probe = await upload(monkeypatch, user_language='en', mode='on', unit_count=2)
    assert admitted(response, staged) and probe.call_count == 2 and gate.call_count == 2
    # The mocked vendor probes never ask the guard; each further window asks it once.
    assert consent.call_count == 2


@pytest.mark.asyncio
async def test_a_refused_further_window_keeps_the_refusal_before_anything_is_staged(monkeypatch):
    # Consent resets between the vendor sample and the self gate's further window: the client
    # keeps its audio and retries; the window never leaves the process.
    monkeypatch.setattr(stt_cap_dispatch, 'sync_allowed', lambda *a, **k: True)
    consent = iter([True, False])
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda *_: next(consent, False))
    speaking(monkeypatch, [SPEECH, pcm_wav(30)])
    gate = self_lid(monkeypatch, 'en')

    def classify(*args, **kwargs):
        assert kwargs['before_probe']()
        return decision('en', True)

    response, staged, probe, contexts = await _upload_all_units(monkeypatch, user_language='en', decision=classify)
    assert response.status_code == 503 and staged == [] and contexts == [] and not gate.called


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'sample', [decision('ja', False), decision('en', False, 0.4), decision('und', False, 0.0), decision('zh', False)]
)
async def test_unsafe_or_unavailable_sample_keeps_the_upload_on_legacy(monkeypatch, sample):
    speaking(monkeypatch)
    writer = Mock(side_effect=AssertionError('unsafe sample wrote batch custody'))
    excluded = Mock()
    monkeypatch.setattr(intake, 'admit', writer)
    monkeypatch.setattr(intake, 'record_admission_exclusion', excluded)
    evidence = IntakeRouteEvidence()
    response, staged, probe = await upload(
        monkeypatch, user_language='en', mode='on', decision=sample, evidence=evidence
    )
    assert response is None and staged == [] and probe.call_count == 1
    writer.assert_not_called()
    assert excluded.call_args.args[1] == 'unknown_multilingual_conversation'
    # The intake outcome counter (#24283) attributes the legacy landing to the language gate.
    assert evidence.language_excluded and not evidence.heavy_owner_excluded


@pytest.mark.asyncio
async def test_refused_sample_probe_keeps_the_refusal_instead_of_legacy(monkeypatch):
    # Consent revoked during the first unit's LID: the guard's refusal wins over the
    # unsafe-sample legacy route, so the client keeps its audio and retries.
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda *_: False)
    monkeypatch.setattr(stt_cap_dispatch, 'sync_allowed', lambda *a, **k: True)
    speaking(monkeypatch)
    unsafe = decision('und', False, 0.0)

    def refused(*args, **kwargs):
        assert kwargs['before_probe']() is False
        return unsafe

    excluded = Mock()
    monkeypatch.setattr(intake, 'record_admission_exclusion', excluded)
    response, staged, _ = await upload(monkeypatch, user_language='en', mode='on', decision=unsafe)
    assert response is None and excluded.call_count == 1  # control: unrefused unsafe sample → legacy
    excluded.reset_mock()
    response, staged, probe = await upload(monkeypatch, user_language='en', mode='on', decision=refused)
    assert probe.call_count == 1
    assert response is not None and response.status_code == 503 and staged == []
    excluded.assert_not_called()


def destructive_decode(monkeypatch):
    """WAL decode deletes every input it reads (utils.sync.files.decode_files_to_wav)."""
    seen = []

    def decode_for_intake(paths, max_seconds, *args, **kwargs):
        seen.extend(paths)
        for path in paths:
            os.remove(path)
        yield audio_unit(100, b'\x01\x00' * 16000)

    monkeypatch.setattr(intake, 'decode_for_intake', decode_for_intake)
    return seen


def wal_upload(tmp_path):
    path = tmp_path / 'audio_omi_pcm16_16000_1_fs160_1761955200.bin'
    path.write_bytes(b'synthetic-wal')
    return path


@pytest.mark.asyncio
async def test_refused_sample_leaves_the_upload_for_legacy_staging(monkeypatch, tmp_path):
    speaking(monkeypatch)
    seen = destructive_decode(monkeypatch)
    wal = wal_upload(tmp_path)
    response, staged, _ = await upload(
        monkeypatch, user_language='en', mode='on', decision=decision('ja', False), paths=[str(wal)]
    )
    assert response is None and staged == []
    # Legacy stages these exact bytes next; a consumed file answered 503 sync_dispatch_unavailable on every retry.
    assert wal.read_bytes() == b'synthetic-wal'
    assert seen != [str(wal)] and [os.path.basename(path) for path in seen] == [wal.name]
    assert not os.path.exists(os.path.dirname(seen[0]))


@pytest.mark.asyncio
async def test_repeated_upload_name_is_never_acknowledged(monkeypatch, tmp_path):
    # Two bodies under one name share one router file: the first is already overwritten.
    speaking(monkeypatch)
    seen = destructive_decode(monkeypatch)
    wal = wal_upload(tmp_path)
    response, staged, probe = await upload(monkeypatch, user_language='en', mode='on', paths=[str(wal), str(wal)])
    assert response is not None and response.status_code == 503 and staged == [] and seen == []
    assert not probe.called and wal.read_bytes() == b'synthetic-wal'


@pytest.mark.asyncio
async def test_admitted_sample_leaves_no_private_link_behind(monkeypatch, tmp_path):
    speaking(monkeypatch)
    seen = destructive_decode(monkeypatch)
    wal = wal_upload(tmp_path)
    response, staged, _ = await upload(monkeypatch, user_language='en', mode='on', paths=[str(wal)])
    assert admitted(response, staged)
    # The router's own finally still removes the caller's file; the private link is intake's.
    assert wal.exists() and not os.path.exists(os.path.dirname(seen[0]))


@pytest.mark.asyncio
@pytest.mark.parametrize('user,conversation', [('ja', None), ('en', 'vi'), ('multi', 'ko-KR')])
async def test_known_unsupported_language_is_never_sampled(monkeypatch, user, conversation):
    response, staged, probe = await upload(monkeypatch, user_language=user, conversation_language=conversation)
    assert response is None and not staged and not probe.called


@pytest.mark.parametrize('raw,expected', [(None, True), ('true', True), ('garbage', True), ('false', False)])
def test_sample_switch_is_default_on(monkeypatch, raw, expected):
    if raw is not None:
        monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED', raw)
    assert admission_language_sample_enabled() is expected


@pytest.mark.parametrize('raw', [None, '', 'true', 'TRUE', 'garbage'])
def test_switch_is_default_on(monkeypatch, raw):
    if raw is not None:
        monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', raw)
    assert admission_language_exclusion_enabled()


@pytest.mark.asyncio
@pytest.mark.parametrize('raw', ['false', 'False', ' false '])
@pytest.mark.parametrize('mode', ['on', 'draining', 'dark'])
async def test_switch_off_restores_old_multi_input_and_staged_bytes(monkeypatch, raw, mode):
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', raw)
    assert not admission_language_exclusion_enabled()
    monkeypatch.setattr(intake, 'batch_admission_language', Mock(side_effect=AssertionError('disabled policy read')))
    bodies = []
    original = intake.with_context

    def capture(wav, context):
        body = original(wav, context)
        bodies.append(body)
        return body

    monkeypatch.setattr(intake, 'with_context', capture)
    response, staged, probe = await upload(monkeypatch, user_language='multi', mode=mode)
    assert admitted(response, staged) and probe.call_args.args[0] == 'multi'
    # Equivalent false spellings retain exactly the same authenticated WAV
    # context bytes, not merely the same admission outcome.
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'false')
    other, other_staged, other_probe = await upload(monkeypatch, user_language='multi', mode=mode)
    assert admitted(other, other_staged) and other_probe.call_args.args == probe.call_args.args
    assert other_probe.call_args.kwargs['surface'] == probe.call_args.kwargs['surface'] == 'batch'
    assert len(bodies) == 2 and bodies[0] == bodies[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('enabled', ['true', 'false'])
async def test_prior_batch_receipt_is_read_without_reclassification_or_data_writes(monkeypatch, enabled):
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', enabled)
    store = MemoryStore()
    store.rows['content', 'synthetic-owner/content'] = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_prior'}
    before = deepcopy(store.rows)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda _: store)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(intake, 'durable_status', lambda *a: None)
    forbidden = Mock(side_effect=AssertionError('existing batch unit reclassified'))
    monkeypatch.setattr(intake, 'batch_artifact_authorize', forbidden)
    monkeypatch.setattr(intake, 'batch_admission_language', forbidden)
    response = await intake.accept_upload(
        uid='synthetic-owner',
        job_id='retry',
        content_id='content',
        paths=[],
        lane='fresh',
        recording_age_seconds=0,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
        policy=BatchUnitPolicy(batch_enabled=True),
    )
    assert response.status_code == 409 and store.rows == before
    assert b'bp_prior' in response.body
    forbidden.assert_not_called()


@pytest.mark.asyncio
async def test_durable_batch_conversation_owner_keeps_its_route(monkeypatch):
    response, staged, _ = await upload(
        monkeypatch, user_language='ja', conversation_language='ja', owner='batch_sync_v1', mode='dark'
    )
    assert admitted(response, staged)


@pytest.mark.asyncio
async def test_exclusion_precedes_legacy_owner_rehome(monkeypatch):
    rehome = Mock(side_effect=AssertionError('excluded upload changed a durable route'))
    monkeypatch.setattr(final_pass_rehome, 'upload_rehome', rehome)
    # Exclusion applies only while the owner still has legacy (dark admits it: see the retired-owner test).
    response, staged, probe = await upload(
        monkeypatch, user_language='multi', conversation_language='ja', owner='legacy_final_pass_v1', mode='on'
    )
    assert response is None and not staged and not probe.called
    rehome.assert_not_called()


@pytest.mark.parametrize('user', ['en', 'multi', 'auto', None])
def test_non_single_language_preferences_require_supported_conversation(user):
    assert batch_admission_language({'language': user}, {}) == (None, 'unknown_multilingual_conversation')


# --- Experiment declared_unsupported_language_route ----------------------------------------------------------
#
# A multilingual-profile user who declares a language Parakeet cannot serve. Off (main): the declaration is
# dropped, the upload is 'multi' on the GPU route and every unit is probed. On: the declaration is kept, the
# upload takes the vendor route at admission and nothing is probed.

DECLARED_ROUTE = 'declared_unsupported_language_route'


@pytest.fixture
def declared_route(monkeypatch):
    """Switch the experiment for the harness account; ``.routes`` records the language each route was chosen for."""
    from config import reliability_experiments

    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    state = SimpleNamespace(on=False, reads=[], routes=[])

    def resolver(key, uid):
        if key == DECLARED_ROUTE:  # other experiments (speech_first_lid) are read per unit and stay off
            state.reads.append((key, uid))
        return state.on and key == DECLARED_ROUTE and uid == 'synthetic-owner'

    async def warmer(uid):
        return None

    monkeypatch.setattr(reliability_experiments, '_resolver', resolver)
    monkeypatch.setattr(reliability_experiments, '_warmer', warmer)
    original = intake.select_route
    monkeypatch.setattr(
        intake, 'select_route', lambda language, **kw: state.routes.append(language) or original(language, **kw)
    )
    return state


async def committed_upload(monkeypatch, **kwargs):
    """A real admission transaction (memory store); returns the response, the stored job row and the probe."""
    store = MemoryStore()
    store.namespace = 'batch_pipeline_dev'
    monkeypatch.setattr(intake, 'admit', lambda *a, **k: admit(*a, **{**k, 'require_artifacts': False}))
    monkeypatch.setattr(intake, 'outbox_for', lambda kind: SimpleNamespace(enqueue=Mock(), wake=Mock()))
    monkeypatch.setattr(intake, 'provider_enqueue', lambda route, outbox, wakes: _provider_enqueue(route))
    response, staged, probe = await upload(monkeypatch, stop_after_staging=False, store=store, **kwargs)
    job = store.rows['jobs', staged[0].segment_id] if staged else None
    return response, job, probe


def _provider_enqueue(route):
    """The admission hook's own transaction body, without the outbox row (covered by the outbox tests)."""
    from utils.batch_pipeline.provider_stt_admission import enqueue_in_transaction

    def enqueue(tx, item, now, policy=None):
        return enqueue_in_transaction(tx, item, now, route=route, policy=policy)

    return enqueue


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['draining', 'dark'])
@pytest.mark.parametrize(
    'user,conversation,declared',
    [('ja', None, 'ja'), ('en', 'ja', 'ja'), ('ko-KR', None, 'ko'), ('ja', 'multi', 'ja'), ('sr', None, 'sr')],
)
async def test_declared_unsupported_language_of_a_profile_user_takes_the_vendor_route_when_on(
    monkeypatch, declared_route, mode, user, conversation, declared
):
    declared_route.on = True
    speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch,
        user_language=user,
        conversation_language=conversation,
        mode=mode,
        profile=MANDARIN_PROFILE,
        real_language=True,
    )
    assert admitted(response, staged)
    # The route is chosen for the declaration and the unit carries it as declared: no probe was needed.
    assert declared_route.routes == [declared]
    assert probe.call_args.args[0] == declared
    assert probe.staged_context['stt_language'] == declared
    assert probe.staged_context['stt_language_evidence'] == 'declared'


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['draining', 'dark'])
@pytest.mark.parametrize(
    'user,conversation,declared',
    [('ja', 'multi', 'ja'), ('ko-KR', 'auto', 'ko'), ('ja', 'xx', 'ja'), ('ja', None, 'ja'), ('en', 'ja', 'ja')],
)
async def test_a_kept_declaration_takes_the_vendor_route_with_language_inheritance_off(
    monkeypatch, declared_route, mode, user, conversation, declared
):
    # The inheritance kill switch restores per-unit detection input ('multi'); it never decided the route. A
    # conversation that holds 'multi', 'auto' or an unknown code must not hide the user's kept declaration.
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED', 'false')
    declared_route.on = True
    speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch, user_language=user, conversation_language=conversation, mode=mode, profile=MANDARIN_PROFILE
    )
    assert admitted(response, staged)
    assert declared_route.routes == [declared]
    assert probe.call_args.args[0] == 'multi'
    assert declared_route.reads == [(DECLARED_ROUTE, 'synthetic-owner')]


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['draining', 'dark'])
@pytest.mark.parametrize('user,conversation', [('ja', None), ('en', 'ja'), ('ko-KR', None), ('sr', None)])
async def test_declared_unsupported_language_of_a_profile_user_is_multi_on_the_gpu_route_when_off(
    monkeypatch, declared_route, mode, user, conversation
):
    # Main's behaviour (PR 26431): pinned here so the experiment's "off" cannot drift.
    speaking(monkeypatch)
    response, staged, probe = await upload(
        monkeypatch, user_language=user, conversation_language=conversation, mode=mode, profile=MANDARIN_PROFILE
    )
    assert admitted(response, staged)
    assert declared_route.routes == ['multi'] and probe.call_args.args[0] == 'multi'
    assert declared_route.reads == [(DECLARED_ROUTE, 'synthetic-owner')]


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [False, True])
async def test_the_stored_job_row_records_the_route_the_experiment_chose(monkeypatch, declared_route, on):
    declared_route.on = on
    speaking(monkeypatch)
    response, job, probe = await committed_upload(
        monkeypatch,
        user_language='ja',
        mode='dark',
        profile=MANDARIN_PROFILE,
        **({'real_language': True} if on else {'decision': decision('ja', False)}),
    )
    assert response.status_code == 202
    if on:
        assert job['policy']['stt_route'] == 'provider'
        assert job['policy']['provider_reason'] == 'unsupported_language'
        assert job['policy']['provider_service'] == 'modulate'
        assert job['requires_compute_admission'] is False
        assert job['stt_route']['stt_route'] == 'provider' and job['stt_route']['language'] == 'ja'
        assert job['projection_binding']['language'] == 'ja'
        assert probe.call_args.args[0] == 'ja'
    else:
        assert job['policy']['stt_route'] == 'parakeet' and job['policy']['provider_reason'] == 'none'
        assert job['requires_compute_admission'] is True
        assert 'stt_route' not in job
        assert probe.call_args.args[0] == 'multi'


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [False, True])
@pytest.mark.parametrize('mode', ['on', 'draining', 'dark'])
async def test_supported_conversation_pin_over_an_unsupported_user_language_stays_classified_on_audio(
    monkeypatch, declared_route, on, mode
):
    # Conversation 'en' + user 'ja': the declaration resolves to 'en'. This is PR 26431's case and the
    # experiment leaves it alone (fix 2 is the audio verdict's business).
    declared_route.on = on
    speaking(monkeypatch, [SPEECH, pcm_wav(30)])
    self_lid(monkeypatch, 'en')
    response, staged, probe = await upload(
        monkeypatch, user_language='ja', conversation_language='en', mode=mode, profile=MANDARIN_PROFILE
    )
    assert admitted(response, staged)
    assert probe.call_args.args[0] == 'multi' and declared_route.routes == ['multi']
    assert declared_route.reads == []


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [False, True])
@pytest.mark.parametrize('mode', ['draining', 'dark'])
@pytest.mark.parametrize(
    'kwargs, route',
    [
        # No profile hits: the declaration was never dropped, with or without the experiment.
        ({'user_language': 'ja', 'profile': None}, 'ja'),
        ({'user_language': 'ja', 'profile': [{'en': 172, 'vi': 1}, {'ja': 1}]}, 'ja'),
        # Single-language mode is an explicit choice and was always trusted.
        ({'user_language': 'ja', 'single': True, 'profile': MANDARIN_PROFILE}, 'ja'),
        # Croatian is Parakeet's; a Serbian-looking profile makes the pin untrusted, so it is classified on audio.
        ({'user_language': 'hr', 'conversation_language': 'hr', 'profile': [{'sr': 30}, {'sr': 30}]}, 'multi'),
        # Nothing declared.
        ({'user_language': 'multi', 'profile': MANDARIN_PROFILE}, 'multi'),
    ],
)
async def test_uploads_outside_the_experiment_route_the_same_on_and_off(
    monkeypatch, declared_route, on, mode, kwargs, route
):
    declared_route.on = on
    speaking(monkeypatch)
    response, staged, _ = await upload(monkeypatch, mode=mode, **kwargs)
    assert admitted(response, staged)
    assert declared_route.routes == [route]
    assert declared_route.reads == []  # the rule is not even read for them


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [False, True])
async def test_legacy_sync_on_still_keeps_a_declared_unsupported_profile_upload_on_legacy(
    monkeypatch, declared_route, on
):
    # While the owner's legacy sync is on the admission exclusion decides before any declaration is used.
    declared_route.on = on
    writer = Mock(side_effect=AssertionError('excluded upload wrote batch custody'))
    monkeypatch.setattr(intake, 'admit', writer)
    evidence = IntakeRouteEvidence()
    response, staged, probe = await upload(
        monkeypatch, user_language='ja', mode='on', profile=MANDARIN_PROFILE, evidence=evidence
    )
    assert response is None and staged == [] and not probe.called and evidence.language_excluded
    assert declared_route.routes == [] and declared_route.reads == []


@pytest.mark.asyncio
@pytest.mark.parametrize('on, route', [(False, 'multi'), (True, 'ja')])
async def test_legacy_sync_on_batch_owner_gets_the_rule_from_before_the_profile(monkeypatch, declared_route, on, route):
    # A batch_sync_v1 owner skips admission. With legacy on there is no vendor route, so the upload stays on
    # Parakeet either way; on, its units carry the declared 'ja' (as before PR 26431) instead of a probe verdict.
    declared_route.on = on
    speaking(monkeypatch)
    response, job, probe = await committed_upload(
        monkeypatch,
        user_language='ja',
        conversation_language='ja',
        mode='on',
        owner='batch_sync_v1',
        profile=MANDARIN_PROFILE,
        **({'real_language': True} if on else {'decision': decision('ja', False)}),
    )
    assert response.status_code == 202 and declared_route.routes == [route]
    assert job['policy']['stt_route'] == 'parakeet' and job['requires_compute_admission'] is True
    assert probe.call_args.args[0] == route


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['draining', 'dark'])
async def test_the_kept_declaration_equals_the_route_before_the_profile_rule(monkeypatch, declared_route, mode):
    # "As before PR 26431": the experiment on gives a profile user what the profile rule's kill switch gives.
    async def run(**env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        declared_route.routes.clear()
        speaking(monkeypatch)
        response, job, probe = await committed_upload(
            monkeypatch, user_language='ja', mode=mode, profile=MANDARIN_PROFILE, real_language=True
        )
        for name in env:
            monkeypatch.delenv(name)
        return response.status_code, job['policy'], job['requires_compute_admission'], probe.call_args.args[0]

    declared_route.on = True
    kept = await run()
    declared_route.on = False
    before = await run(BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED='false')
    assert kept == before and kept[1]['stt_route'] == 'provider'
