"""Batch-custody lab lane: invented-text metric, vendor cassette keying, LID replay and the custody driver.

The near-silent arms reproduce of the owner's invented-text cards (SCA-6889): a near-silent
unit leaves the worker (``unsupported_language`` after a ``ja`` LID verdict, or ``empty_asr`` for a declared
English speaker), quarantine recovery sends it to Velma ``multi``, and Velma's subtitle credit and kana land on
the conversation labelled ``words_provider='legacy_sync'``. With ``speech_first_lid`` on the same units close
below the speech floor with no vendor call.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from testing.pipeline_lab.lanes.custody import (
    RECORD_COMMAND,
    CustodyUnit,
    VendorCassette,
    VendorMiss,
    lid_replay,
    replay_custody,
)
from testing.pipeline_lab.scenario.fixtures import custody_synthetic as synthetic
from testing.pipeline_lab.scenario.invented_text import classify, invented_report
from testing.pipeline_lab.stt_routing.routing import LidCache, SelfLidCache

GUARDED_ROUTE_OFF = {'intake': {'BATCH_ADMISSION_GUARDED_UNIT_PROVIDER_ENABLED': 'false'}}


# ----------------------------------------------------------------------------- metric
@pytest.mark.parametrize(
    'text,label',
    [
        ('', 'empty'),
        ('Thank you for watching.', 'credit'),
        ('Norsk teksting av Nicolai Winther', 'credit'),
        ('Terima kasih telah menonton', 'credit'),
        ('ご視聴ありがとうございました', 'credit'),
        ('はい、そうです', 'script'),
        ('det er ikke så bra', 'latin_foreign'),
        ('so I think we should ship it today', 'ok'),
        ('我们明天开会 okay', 'script'),
    ],
)
def test_classify_labels_invented_text(text, label):
    assert classify(text) == label


def test_classify_spoken_cjk_is_not_invented_but_credits_still_are():
    assert classify('我们明天开会 okay', spoken_scripts=('cjk',)) == 'ok'
    assert classify('感谢观看', spoken_scripts=('cjk',)) == 'credit'


def test_invented_report_breaks_down_by_provider_and_stage_without_text():
    segments = [
        {
            'conversation_id': 'a',
            'text': 'Thank you for watching.',
            'words_provider': 'legacy_sync',
            'stage': 'recovery',
        },
        {'conversation_id': 'a', 'text': 'はい', 'words_provider': 'legacy_sync', 'stage': 'recovery'},
        {'conversation_id': 'b', 'text': 'we met at noon', 'words_provider': 'parakeet', 'stage': 'worker'},
        {'conversation_id': 'b', 'text': 'Thanks for watching', 'words_provider': 'soniox', 'stage': 'recovery'},
        {'conversation_id': 'c', 'text': '   ', 'words_provider': 'parakeet', 'stage': 'worker'},
    ]
    report = invented_report(segments)
    assert report['segments'] == 4
    assert report['invented_segments'] == 3
    assert report['invented_segments.credit'] == 2
    assert report['invented_segments.script'] == 1
    assert report['invented_segments.provider.legacy_sync'] == 2
    assert report['invented_segments.provider.soniox'] == 1
    assert report['invented_segments.stage.recovery'] == 3
    assert report['invented_words'] == 4 + 2 + 3  # kana count one word per character
    assert report['conversations'] == 2  # an empty-only conversation is not a card
    assert report['invented_only_conversations'] == 1
    assert all(isinstance(v, int) for v in report.values())


# ----------------------------------------------------------------------------- vendor cassette
def _velma_row(tmp_path: Path, audio: bytes) -> Path:
    directory = tmp_path / 'stt_vendor'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'modulate-{VendorCassette.digest(audio)}.json'
    path.write_text(json.dumps({'provider': 'modulate', 'body': synthetic.velma_body()}))
    return path


def test_vendor_cassette_keys_on_the_exact_request_bytes(tmp_path):
    audio = b'RIFF-exact-request'
    _velma_row(tmp_path, audio)
    cassette = VendorCassette(tmp_path, fixtures=None)
    original = Mock(side_effect=AssertionError('replay never calls the vendor'))
    replay = cassette.modulate(original)

    words, language = replay(audio, return_language=True, attempts=2)
    assert [w['text'] for w in words] == list(synthetic.INVENTED_VELMA_TEXT)  # parsed by modulate_batch_words
    assert words[0]['timestamp'] == [12.0, 13.4]
    assert cassette.served == [
        {'provider': 'modulate', 'digest': VendorCassette.digest(audio)[:12], 'source': 'stt_vendor'}
    ]

    with pytest.raises(VendorMiss) as miss:
        replay(audio + b'\0', return_language=True)
    assert RECORD_COMMAND in str(miss.value)
    assert VendorCassette.digest(audio + b'\0')[:12] in str(miss.value)
    original.assert_not_called()


def test_vendor_record_mode_refuses_without_a_spend_cap(tmp_path):
    original = Mock(side_effect=AssertionError('no vendor call without a cap'))
    replay = VendorCassette(tmp_path, record=True, fixtures=None, secret_file='/nonexistent').modulate(original)
    with pytest.raises(VendorMiss, match='--stt-budget-usd'):
        replay(b'RIFF-new', return_language=True)
    original.assert_not_called()


def test_soniox_replay_is_keyed_and_misses_loudly(tmp_path):
    audio = b'RIFF-soniox'
    (tmp_path / 'stt_vendor').mkdir()
    (tmp_path / 'stt_vendor' / f'soniox-{VendorCassette.digest(audio)}.json').write_text(
        json.dumps({'provider': 'soniox', 'result': [[{'text': 'hi', 'timestamp': [0.1, 0.3]}], 'en']})
    )
    replay = VendorCassette(tmp_path, fixtures=None).soniox()
    assert replay(audio, 1.0, second_chance=True) == ([{'text': 'hi', 'timestamp': [0.1, 0.3]}], 'en')
    with pytest.raises(VendorMiss, match='soniox'):
        replay(b'other', 1.0)


# ----------------------------------------------------------------------------- LID replay
def test_lid_replay_answers_the_product_probe_from_the_committed_fixture(tmp_path):
    from testing.pipeline_lab.cassette.adapters import pcm16_to_wav
    from utils.stt.batch_language import resolve_language

    wav = pcm16_to_wav(synthetic.near_silent_unit())
    with lid_replay(LidCache(tmp_path, record=False)):
        decision = resolve_language('multi', wav, surface='batch')
    assert (decision.language, decision.evidence) == ('ja', 'audio_lid')


# ----------------------------------------------------------------------------- driver
@functools.lru_cache(maxsize=None)
def _run(name: str, arm=()):
    overrides = dict(arm) or None
    root = Path('/nonexistent-pipeline-lab-root')  # replay only: committed fixtures, never a private root
    lid, vendor = LidCache(root, record=False), VendorCassette(None)
    if name == 'red_unsupported_language':
        return replay_custody(
            [CustodyUnit(synthetic.near_silent_unit())],
            lid=lid,
            vendor=vendor,
            stage_overrides=GUARDED_ROUTE_OFF,
            overrides=overrides,
        )
    if name == 'red_empty_asr':
        return replay_custody(
            [CustodyUnit(synthetic.near_silent_unit())],
            lid=lid,
            vendor=vendor,
            input_language='en',
            overrides=overrides,
        )
    if name == 'red_record_proof':
        return replay_custody(
            [CustodyUnit(synthetic.near_silent_unit())],
            lid=lid,
            vendor=vendor,
            language_source='record',
            self_lid=SelfLidCache(root, record=False),
            overrides=overrides,
        )
    if name == 'prod_intake_ja':
        return replay_custody([CustodyUnit(synthetic.near_silent_unit())], lid=lid, vendor=vendor)
    if name == 'control':
        return replay_custody(
            [CustodyUnit(synthetic.speech_unit(), synthetic.speech_words())],
            lid=lid,
            vendor=vendor,
            input_language='en',
        )
    raise KeyError(name)


@pytest.mark.slow  # whole custody pipeline (real Silero VAD); over the fast-unit CPU limit
def test_control_speech_keeps_its_worker_words():
    result = _run('control')
    (unit,) = result.units
    assert unit['raw_words'] > 0 and 'legacy_home_reason' in unit and unit['v3_home_reasons']
    assert unit['worker'] == 'success' and unit['outcome'] == 'worker:words'
    text = ' '.join(s['text'] for s in result.segments)
    assert 'synthetic test recording' in text and 'sample ends here' in text
    assert {(s['words_provider'], s['stage']) for s in result.segments} == {('parakeet', 'worker')}
    assert invented_report(result.segments)['invented_segments'] == 0


@pytest.mark.slow  # whole custody pipeline (real Silero VAD); over the fast-unit CPU limit
def test_red_unsupported_language_reaches_velma_through_recovery():
    """The reproduction itself: every step is the product's, the invented text carries the recovery label."""
    result = _run('red_unsupported_language')
    (unit,) = result.units
    assert unit['lid'] == {'language': 'ja', 'evidence': 'audio_lid'}
    assert unit['frozen_language'] == 'ja'
    assert unit['worker'] == 'vad_windows:unsupported_language'
    assert unit['recovery'] == 'recovered'
    assert result.driver['vendor_served'][0]['provider'] == 'modulate'
    assert {(s['words_provider'], s['stage']) for s in result.segments} == {('legacy_sync', 'recovery')}


@pytest.mark.slow  # whole custody pipeline (real Silero VAD); over the fast-unit CPU limit
def test_red_empty_asr_reaches_velma_for_a_declared_english_speaker():
    result = _run('red_empty_asr')
    assert result.units[0]['bound_worker_vad']
    (unit,) = result.units
    assert unit['lid']['evidence'] == 'declared' and unit['frozen_language'] == 'en'
    assert unit['worker'] == 'assemble_words:empty_asr'
    assert unit['recovery'] == 'recovered'
    assert {(s['words_provider'], s['stage']) for s in result.segments} == {('legacy_sync', 'recovery')}


@pytest.mark.slow  # whole custody pipeline (real Silero VAD); over the fast-unit CPU limit
def test_red_record_proof_freezes_und_and_reaches_velma():
    """The production route for a native record with an auto pin: one window's ja verdict freezes the unit und."""
    result = _run('red_record_proof')
    (unit,) = result.units
    assert unit['lid'] == {'language': 'und', 'evidence': 'unavailable'} and unit['frozen_language'] == 'und'
    assert unit['worker'] == 'vad_windows:unsupported_language'
    assert unit['recovery'] == 'recovered'
    assert {(s['words_provider'], s['stage']) for s in result.segments} == {('legacy_sync', 'recovery')}


@pytest.mark.slow  # whole custody pipeline (real Silero VAD); over the fast-unit CPU limit
def test_prod_intake_routes_a_ja_unit_to_the_provider_stage():
    """backend-sync sets BATCH_ADMISSION_GUARDED_UNIT_PROVIDER_ENABLED: a ja unit never meets the worker there."""
    result = _run('prod_intake_ja')
    (unit,) = result.units
    assert unit['route'] == 'provider:modulate' and unit['worker'] == '-'
    # The provider stage's own Velma call answers empty: the unit closes as strict-VAD silence, never recovery.
    assert (unit['provider'], unit['outcome']) == ('done', 'provider:silence')
    assert 'recovery' not in unit and result.segments == []


SPEECH_FIRST = (('OMI_RELIABILITY_EXPERIMENTS', 'speech_first_lid'),)  # hashable: _run is cached
RED = ['red_unsupported_language', 'red_record_proof', 'red_empty_asr']


@pytest.mark.slow  # whole custody pipeline (real Silero VAD); over the fast-unit CPU limit
@pytest.mark.parametrize('name', RED)
def test_near_silent_unit_invents_text_with_the_rule_off(name):
    """The reproduction: refused, record-proof and empty-ASR near-silent units reach Velma, which invents text."""
    report = invented_report(_run(name).segments)
    assert report['invented_segments'] > 0
    assert report['invented_segments.provider.legacy_sync'] == report['invented_segments']


@pytest.mark.slow  # whole custody pipeline (real Silero VAD); over the fast-unit CPU limit
@pytest.mark.parametrize('name', RED)
def test_near_silent_unit_invents_no_text_with_speech_first_lid(name):
    """The fix (SCA-6889): below the 1 s strict-VAD floor recovery closes the unit with no vendor call."""
    result = _run(name, SPEECH_FIRST)
    assert invented_report(result.segments)['invented_segments'] == 0
    assert not [segment for segment in result.segments if segment.get('words_provider') == 'legacy_sync']
