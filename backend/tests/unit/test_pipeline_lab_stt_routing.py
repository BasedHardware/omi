"""Pipeline lab STT routing: production's batch route per audio recording, under an arm's env.

Synthetic inputs only (no network, no real audio): a fake LID answer and a generated tone."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from testing.pipeline_lab.stt_routing import compare_metrics, routing
from testing.pipeline_lab.stt_routing.routing import MULTILINGUAL, PARAKEET, Inputs, LidCache, RoutingError, decide
from utils.stt.batch_language import LanguageDecision

PROFILE = [{'ja': 33}, {'en': 17, 'ja': 30}, {'vi': 28}]
MULTI_USER = {'language': 'en', 'transcription_preferences': {'single_language_mode': False}}
PCM = (np.sin(np.arange(16000 * 4) / 8.0) * 3000).astype('<i2').tobytes()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in (
        'BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED',
        'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED',
        'BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED',
        'STT_PRERECORDED_MODEL',
    ):
        monkeypatch.delenv(name, raising=False)


def windows(count):
    from testing.pipeline_lab.cassette.adapters import pcm16_to_wav

    return [pcm16_to_wav(PCM[i * 3200 : i * 3200 + 32000] or PCM) for i in range(count)]


@pytest.fixture
def speech(monkeypatch):
    """The product's strict-VAD sample windows, stubbed: synthetic tones have no speech to find."""
    from utils.batch_pipeline import intake

    state = {'count': 3}
    monkeypatch.setattr(intake, '_speech_windows', lambda wav: windows(state['count']) if state['count'] else None)
    return state


def self_lid(language):
    seen = []

    def answer(wav):
        seen.append(len(wav))
        return language(len(seen)) if callable(language) else language

    answer.seen = seen
    return answer


def lid(language, confidence=0.999):
    calls = []

    def answer(pcm16):
        calls.append(len(pcm16))
        return LanguageDecision(language, confidence, 'audio_lid', 30.0)

    answer.calls = calls
    return answer


def test_pinned_en_goes_straight_to_parakeet_without_a_probe():
    probe = lid('zh')
    route = decide(MULTI_USER, {'language': 'en'}, PCM, lid=probe)
    assert (route.route, route.reason, route.language) == (PARAKEET, 'admitted_pinned', 'en')
    assert probe.calls == []


USER = {**MULTI_USER, 'live_stt_language_sessions_v2': PROFILE}
LEGACY = {'STT_PRERECORDED_MODEL': 'parakeet,modulate-velma-2'}


def test_sampled_upload_with_zh_first_window_goes_to_legacy(speech):
    with routing.patched_environ(LEGACY):
        route = decide(USER, {'language': 'en'}, PCM, lid=lid('zh'), self_lid=self_lid('en'))
    assert route.reason == 'legacy:sampled_first_window_unsafe' and route.lid_language == 'zh'
    assert route.route == MULTILINGUAL and route.pieces


def test_sampled_upload_admitted_only_when_every_later_window_is_supported(speech):
    probe = self_lid('en')
    route = decide(USER, {'language': 'en'}, PCM, lid=lid('en'), self_lid=probe)
    assert (route.route, route.reason, route.self_lid_windows) == (PARAKEET, 'sampled:admitted', 2)
    assert len(probe.seen) == 2


def test_one_chinese_window_later_in_the_upload_refuses_it(speech):
    with routing.patched_environ(LEGACY):
        route = decide(
            USER, {'language': 'en'}, PCM, lid=lid('en'), self_lid=self_lid(lambda n: 'zh' if n == 2 else 'en')
        )
    assert route.reason == 'legacy:sampled_later_window_unsupported'


def test_long_and_silent_uploads_are_refused_before_any_probe(speech):
    from utils.batch_pipeline.intake import SAMPLE_SCAN_SECONDS

    probe = lid('en')
    long_pcm = bytes(int(SAMPLE_SCAN_SECONDS + 1) * 32000)
    with routing.patched_environ(LEGACY):
        assert decide(USER, {}, long_pcm, lid=probe, self_lid=self_lid('en')).reason.startswith(
            'legacy:sampled_over_scan_limit'
        )
        speech['count'] = 0
        assert decide(USER, {}, PCM, lid=probe, self_lid=self_lid('en')).reason == 'legacy:sampled_no_speech'


def test_low_confidence_english_first_window_is_not_parakeet_safe(speech):
    with routing.patched_environ(LEGACY):
        route = decide(USER, {'language': 'en'}, PCM, lid=lid('en', 0.6), self_lid=self_lid('en'))
    assert route.reason == 'legacy:sampled_first_window_unsafe'


def test_the_arm_env_decides(speech):
    with routing.patched_environ({**LEGACY, 'BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED': 'false'}):
        assert decide(USER, {'language': 'en'}, PCM, lid=lid('zh'), self_lid=self_lid('en')).reason == 'admitted_pinned'
    with routing.patched_environ(LEGACY):
        assert decide(USER, {'language': 'en'}, PCM, lid=lid('zh'), self_lid=self_lid('en')).route != PARAKEET


def test_legacy_files_route_separately_and_mix():
    answers = iter(['en', 'zh'])

    def per_file(pcm16):
        return LanguageDecision(next(answers, 'zh'), 0.999, 'audio_lid', 2.0)

    two_files = bytes(32000 * 4)
    with routing.patched_environ(LEGACY):
        route = decide(USER, {'language': 'zz-unknown'}, two_files, lid=per_file, legacy_file_seconds=2)
    assert route.route == routing.MIXED and [p[2] for p in route.pieces] == [PARAKEET, MULTILINGUAL]
    assert route.lid_probes == 2


def test_patched_environ_restores_and_skips_lab_keys(monkeypatch):
    monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'true')
    with routing.patched_environ(
        {'BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED': 'false', routing.INPUTS_ENV: '/private/inputs.json'}
    ):
        import os

        assert os.environ['BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED'] == 'false'
        assert routing.INPUTS_ENV not in os.environ
    import os

    assert os.environ['BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED'] == 'true'


def test_cassette_pin_maps_a_route_to_its_stand_in():
    route = decide(MULTI_USER, {'language': 'en'}, PCM, lid=lid('en'))
    pin = routing.cassette_pin(route, {PARAKEET: {'provider': 'parakeet_local', 'model': 'cpu'}})
    assert pin == {'provider': 'parakeet_local', 'model': 'cpu', 'language': 'en'}
    mixed = routing.cassette_pin(route, {MULTILINGUAL: {'provider': 'modulate', 'model': 'velma-2'}}, MULTILINGUAL)
    assert mixed == {'provider': 'modulate', 'model': 'velma-2', 'language': 'multi'}


def test_inputs_and_enable_flag(tmp_path):
    assert not routing.enabled({})
    assert routing.enabled({routing.ROUTING_ENV: 'product'})
    with pytest.raises(RoutingError):
        Inputs.load({})
    path = tmp_path / 'inputs.json'
    path.write_text(json.dumps({'user': MULTI_USER, 'conversations': {'A': {'language': 'de'}}}))
    inputs = Inputs.load({routing.INPUTS_ENV: str(path)})
    assert inputs.conversation('A') == {'language': 'de'} and inputs.conversation('B') == {}


def test_lid_cache_replays_and_refuses_a_miss_without_record(tmp_path):
    cache = LidCache(tmp_path, record=False)
    with pytest.raises(RoutingError, match='no recorded LID answer'):
        cache.decision(PCM)
    body, _ = routing._probe(PCM)
    import hashlib

    (tmp_path / 'lid').mkdir()
    (tmp_path / 'lid' / f'{hashlib.sha256(body).hexdigest()}.json').write_text(
        json.dumps({'language': 'zh', 'confidence': 0.99, 'evidence': 'audio_lid'})
    )
    decision = cache.decision(PCM)
    assert (decision.language, decision.parakeet_safe, cache.calls) == ('zh', False, 0)


def test_compare_metric_counts_unsupported_speech_on_parakeet(tmp_path, monkeypatch):
    run = tmp_path / 'arm'
    (run / 'evening').mkdir(parents=True)
    (run / 'verdict.json').write_text(json.dumps({'scenarios': [{'name': 'evening'}]}))
    rows = [
        {'audio_seconds': 60.0, 'route': {'route': 'parakeet', 'reason': 'admitted_pinned', 'audio_sha256': 'aaaa'}},
        {
            'audio_seconds': 30.0,
            'route': {'route': 'multilingual', 'lid_language': 'zh', 'lid_probes': 1, 'audio_sha256': 'bbbb'},
        },
        {'audio_seconds': 10.0, 'route': {'route': 'parakeet', 'audio_sha256': 'cccc'}},
    ]
    (run / 'evening' / 'result.json').write_text(json.dumps({'audio': {'recordings': rows}}))
    reference = tmp_path / 'reference.json'
    reference.write_text(
        json.dumps({'aaaa': {'speech_s': 50, 'unsupported_s': 40}, 'bbbb': {'speech_s': 25, 'unsupported_s': 20}})
    )
    monkeypatch.setenv(compare_metrics.REFERENCE_ENV, str(reference))
    out = compare_metrics.stt_routing_metrics(Path(run))
    assert out['recordings'] == 3 and out['parakeet_recordings'] == 2 and out['lid_probes'] == 1
    assert out['unsupported_on_parakeet_s'] == 40 and out['unsupported_s'] == 60 and out['unreferenced'] == 1
    assert out['unsupported_on_parakeet_share'] == round(40 / 60, 3)


def test_a_refused_upload_counts_only_the_windows_the_self_gate_classified(speech):
    with routing.patched_environ(LEGACY):
        route = decide(
            USER, {'language': 'en'}, PCM, lid=lid('en'), self_lid=self_lid(lambda n: 'zh' if n == 1 else 'en')
        )
    assert route.reason == 'legacy:sampled_later_window_unsupported' and route.self_lid_windows == 1


def test_a_profiled_upload_carries_the_multilingual_profile_reason():
    from config.batch_pipeline_language import MULTILINGUAL_PROFILE

    long_pcm = bytes(32000 * 601)
    with routing.patched_environ(LEGACY):
        route = decide(USER, {'language': 'en'}, long_pcm, lid=lid('zh'), self_lid=self_lid('en'))
    assert route.reason == 'legacy:sampled_over_scan_limit'
    with routing.patched_environ({**LEGACY, 'BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED': 'false'}):
        assert decide(USER, {'language': 'en'}, PCM, lid=lid('zh')).reason == f'legacy:{MULTILINGUAL_PROFILE}'


def test_a_uniform_legacy_upload_keeps_the_first_files_language():
    answers = iter(['de', 'fr'])

    def per_file(pcm16):
        return LanguageDecision(next(answers), 0.999, 'audio_lid', 2.0)

    with routing.patched_environ(LEGACY):
        route = decide(USER, {'language': 'zz-unknown'}, bytes(32000 * 4), lid=per_file, legacy_file_seconds=2)
    assert route.route == PARAKEET and route.language == 'de'


def test_an_empty_legacy_upload_is_an_error_not_a_route():
    with pytest.raises(RoutingError, match='no audio'):
        routing._legacy(b'', 'x', lid=lid('en'), file_seconds=2)


def test_cassette_pin_never_returns_an_empty_key():
    route = decide(MULTI_USER, {'language': 'en'}, PCM, lid=lid('en'))
    pin = routing.cassette_pin(route, {}, MULTILINGUAL)
    assert pin == {'language': 'multi'}  # no provider/model: the caller refuses it instead of matching anything


def test_recording_a_lid_answer_needs_a_ledger_and_settles_its_price(tmp_path, monkeypatch):
    from testing.pipeline_lab.ledger import SpendLedger

    with pytest.raises(RoutingError, match='budget'):
        LidCache(tmp_path, record=True, secret_file='unused').decision(PCM)
    ledger = SpendLedger(tmp_path / 'ledger.json', budget_usd=1.0)
    cache = LidCache(tmp_path, record=True, secret_file='unused', ledger=ledger)
    monkeypatch.setattr(cache, '_detect', lambda body: {'language': 'zh', 'confidence': 0.99, 'evidence': 'audio_lid'})
    assert cache.decision(PCM).language == 'zh' and cache.calls == 1
    _, seconds = routing._probe(PCM)
    snapshot = ledger.snapshot()
    assert snapshot['settled_usd'] == round(routing.lid_probe_usd(seconds), 6) > 0
    assert snapshot['in_flight_usd'] == 0
    cache.decision(PCM)  # replayed: no second charge
    assert cache.calls == 1 and ledger.snapshot()['settled_usd'] == snapshot['settled_usd']


def test_a_failed_probe_releases_its_reservation(tmp_path, monkeypatch):
    from testing.pipeline_lab.ledger import SpendLedger

    ledger = SpendLedger(tmp_path / 'ledger.json', budget_usd=1.0)
    cache = LidCache(tmp_path, record=True, secret_file='unused', ledger=ledger)

    def fail(body):
        raise RoutingError('LID probe failed: upstream_error')

    monkeypatch.setattr(cache, '_detect', fail)
    with pytest.raises(RoutingError):
        cache.decision(PCM)
    assert ledger.snapshot()['committed_usd'] == 0


def test_routed_record_run_needs_a_spend_cap(tmp_path, monkeypatch):
    from testing.pipeline_lab.scenario.audio import AudioError, prepare
    from testing.pipeline_lab.scenario.spec import load_scenario

    monkeypatch.setenv('OMI_PIPELINE_LAB_ROOT', str(tmp_path / 'lab'))
    import wave

    with wave.open(str(tmp_path / 'a.wav'), 'wb') as handle:
        handle.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        handle.writeframes(PCM)
    raw = {
        'name': 'routed',
        'origins': [{'id': 'O'}],
        'recordings': [{'id': 'B', 'origin': 'O', 'session': 'S1', 'audio_file': 'a.wav'}],
    }
    (tmp_path / 'case.json').write_text(json.dumps(raw))
    (tmp_path / 'inputs.json').write_text(json.dumps({'user': USER}))
    env = {routing.ROUTING_ENV: 'product', routing.INPUTS_ENV: str(tmp_path / 'inputs.json')}
    scenario = load_scenario(tmp_path / 'case.json')
    with pytest.raises(AudioError, match='to map parakeet, multilingual before any paid probe'):
        prepare(scenario, mode='record-vendor', root=tmp_path / 'lab', env=env)
    pins = {PARAKEET: {'provider': 'parakeet_local', 'model': 'cpu'}, MULTILINGUAL: {'provider': 'm', 'model': 'v'}}
    env[routing.CASSETTES_ENV] = json.dumps(pins)
    with pytest.raises(AudioError, match='stt-budget-usd'):
        prepare(scenario, mode='record-vendor', root=tmp_path / 'lab', env=env)


def test_legacy_files_take_multi_without_a_probe_when_the_language_guard_is_off():
    probe = lid('en')
    with routing.patched_environ({**LEGACY, 'STT_PRERECORDED_LANGUAGE_GUARD_ENABLED': 'false'}):
        route = decide(USER, {'language': 'zz-unknown'}, bytes(32000 * 4), lid=probe, legacy_file_seconds=2)
        selected = routing._service('multi')  # resolve_file: the selector's own answer for 'multi'
    assert probe.calls == [] and (route.provider, route.model) == selected[:2] and route.lid_probes == 0


def test_a_sub_second_legacy_recording_still_has_a_route():
    with routing.patched_environ(LEGACY):
        route = decide(USER, {'language': 'zz-unknown'}, bytes(16000), lid=lid('zh'), legacy_file_seconds=2)
    assert route.route == MULTILINGUAL and route.pieces == ((0.0, 0.5, MULTILINGUAL),)


def test_an_ambient_switch_never_stands_in_for_the_arm(monkeypatch, speech):
    # The lab's own process has the kill switch off; the arm's env does not set it, so production's default
    # (on) decides.
    monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'false')
    with routing.patched_environ(LEGACY):
        import os

        assert 'BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED' not in os.environ
        assert decide(USER, {'language': 'en'}, PCM, lid=lid('zh'), self_lid=self_lid('en')).route != PARAKEET
    import os

    assert os.environ['BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED'] == 'false'


def test_a_sent_probe_that_failed_stays_charged(tmp_path, monkeypatch):
    from testing.pipeline_lab.ledger import SpendLedger

    ledger = SpendLedger(tmp_path / 'ledger.json', budget_usd=1.0)
    cache = LidCache(tmp_path, record=True, secret_file='unused', ledger=ledger)

    def timeout(body):
        raise routing.ProbeFailed('timeout')

    monkeypatch.setattr(cache, '_detect', timeout)
    with pytest.raises(RoutingError):
        cache.decision(PCM)
    assert ledger.snapshot()['settled_usd'] > 0

    def unsent(body):
        raise routing.ProbeFailed('no_key')

    before = ledger.snapshot()['settled_usd']
    monkeypatch.setattr(cache, '_detect', unsent)
    with pytest.raises(RoutingError):
        cache.decision(PCM)
    assert ledger.snapshot()['settled_usd'] == before and ledger.snapshot()['in_flight_usd'] == 0


def test_a_single_language_legacy_upload_is_selected_without_a_probe():
    probe = lid('en')
    user = {'language': 'ja', 'transcription_preferences': {'single_language_mode': True}}
    with routing.patched_environ(LEGACY):
        route = decide(user, {'language': 'ja'}, bytes(32000 * 4), lid=probe, legacy_file_seconds=2)
        selected = routing._service('ja')
    assert route.reason == 'legacy:known_unsupported_language' and probe.calls == []
    assert (route.provider, route.model, route.lid_probes) == (*selected[:2], 0)


# --- Owners without legacy sync (draining or dark): where the vendor route exists ------------------------------

JAPANESE_USER = {
    'language': 'ja',
    'transcription_preferences': {'single_language_mode': False},
    'live_stt_language_sessions_v2': [{'en': 4, 'ja': 21}, {'ja': 33}, {'en': 17, 'ja': 30}],
}
DECLARED_ROUTE = {'OMI_RELIABILITY_EXPERIMENTS': 'declared_unsupported_language_route'}


def without_legacy(user, conversation, env, answer):
    with routing.patched_environ({**LEGACY, **env}):
        return decide(user, conversation, PCM, lid=answer, legacy_sync='dark')


def test_declared_japanese_of_a_profile_user_is_refused_on_the_gpu_until_the_experiment_keeps_it():
    # Off (main): the declaration is dropped, the upload is 'multi' on the GPU, one probe hears Japanese and
    # the worker refuses the unit; a vendor transcribes it only after the recovery sweep.
    probe = lid('ja')
    off = without_legacy(JAPANESE_USER, {}, {}, probe)
    assert (off.route, off.reason) == ('multilingual', 'gpu_refused:unsupported_language')
    assert off.gpu_refused is True and off.lid_probes == 1 and len(probe.calls) == 1
    assert off.admission_language == 'multi' and off.lid_language == 'ja'
    # On: the declaration is kept, the vendor has the upload from admission, nothing is probed or refused.
    probe = lid('ja')
    on = without_legacy(JAPANESE_USER, {}, DECLARED_ROUTE, probe)
    assert (on.route, on.reason) == ('multilingual', 'vendor:unsupported_language')
    assert on.gpu_refused is False and on.lid_probes == 0 and probe.calls == []
    assert on.admission_language == 'ja' and on.language == 'ja'
    assert on.summary()['gpu_refused'] is False and off.summary()['gpu_refused'] is True


@pytest.mark.parametrize('env', [{}, DECLARED_ROUTE])
def test_without_legacy_every_other_upload_routes_the_same_with_and_without_the_experiment(env):
    # A supported conversation pin over the Japanese preference (PR 26431's case): classified on audio.
    pinned = without_legacy(JAPANESE_USER, {'language': 'en'}, env, lid('ja'))
    assert (pinned.reason, pinned.lid_probes, pinned.gpu_refused) == ('gpu_refused:unsupported_language', 1, True)
    spoke_english = without_legacy(JAPANESE_USER, {'language': 'en'}, env, lid('en'))
    assert (spoke_english.route, spoke_english.reason) == ('parakeet', 'gpu:probed')
    assert spoke_english.gpu_refused is False and spoke_english.language == 'en'
    # No profile hits: the declaration was never dropped, so the vendor already had this upload.
    plain = {**JAPANESE_USER, 'live_stt_language_sessions_v2': []}
    probe = lid('ja')
    assert without_legacy(plain, {}, env, probe).reason == 'vendor:unsupported_language' and probe.calls == []
    # An English speaker with an English pin keeps Parakeet without a probe.
    english = {'language': 'en', 'transcription_preferences': {'single_language_mode': False}}
    probe = lid('en')
    route = without_legacy(english, {'language': 'en'}, env, probe)
    assert (route.route, route.reason, route.lid_probes) == ('parakeet', 'gpu:pinned', 0) and probe.calls == []
    # An uncertain probe is frozen 'und': the worker's barrier holds, so it is a refusal too.
    unsure = without_legacy(JAPANESE_USER, {'language': 'en'}, env, lid('en', confidence=0.5))
    assert unsure.reason == 'gpu_refused:unsupported_language'


def test_legacy_on_is_untouched_by_the_experiment(speech):
    # With legacy sync on the upload never reaches the declaration: the admission exclusion sends it to legacy.
    for env in ({}, DECLARED_ROUTE):
        with routing.patched_environ({**LEGACY, **env}):
            route = decide(JAPANESE_USER, {}, PCM, lid=lid('ja'), self_lid=self_lid('ja'))
        assert route.reason == 'legacy:known_unsupported_language' and route.gpu_refused is None


def test_an_ambient_experiment_never_stands_in_for_the_arm(monkeypatch):
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'declared_unsupported_language_route')
    assert without_legacy(JAPANESE_USER, {}, {}, lid('ja')).reason == 'gpu_refused:unsupported_language'


def test_inputs_carry_the_legacy_mode(tmp_path):
    path = tmp_path / 'inputs.json'
    path.write_text(json.dumps({'user': JAPANESE_USER, 'legacy_sync': 'dark'}))
    assert routing.Inputs.load({routing.INPUTS_ENV: str(path)}).legacy_sync == 'dark'
    path.write_text(json.dumps({'user': JAPANESE_USER}))
    assert routing.Inputs.load({routing.INPUTS_ENV: str(path)}).legacy_sync == 'on'
    path.write_text(json.dumps({'user': JAPANESE_USER, 'legacy_sync': 'off'}))
    with pytest.raises(routing.RoutingError):
        routing.Inputs.load({routing.INPUTS_ENV: str(path)})


def test_a_committed_synthetic_lid_answer_replays_without_a_private_root(tmp_path):
    fixtures = tmp_path / 'fixtures'
    fixtures.mkdir()
    body, _ = routing._probe(PCM)
    digest = hashlib.sha256(body).hexdigest()
    (fixtures / f'{digest}.json').write_text(
        json.dumps({'language': 'ja', 'confidence': 0.99, 'evidence': 'audio_lid'})
    )
    cache = routing.LidCache(tmp_path / 'root', record=False, fixtures=fixtures)
    decision = cache.decision(PCM)
    assert (decision.language, decision.parakeet_safe, cache.calls) == ('ja', False, 0)
    with pytest.raises(routing.RoutingError):
        routing.LidCache(tmp_path / 'root', record=False, fixtures=None).decision(PCM)


def test_compare_metric_counts_gpu_refusals_and_vendor_admissions(tmp_path):
    run = tmp_path / 'arm'
    (run / 'story').mkdir(parents=True)
    (run / 'verdict.json').write_text(json.dumps({'scenarios': [{'name': 'story'}]}))
    rows = [
        {
            'audio_seconds': 9.0,
            'route': {
                'route': 'multilingual',
                'reason': 'vendor:unsupported_language',
                'lid_probes': 0,
                'gpu_refused': False,
            },
        },
        {
            'audio_seconds': 9.0,
            'route': {
                'route': 'multilingual',
                'reason': 'gpu_refused:unsupported_language',
                'lid_probes': 1,
                'gpu_refused': True,
            },
        },
        {
            'audio_seconds': 9.0,
            'route': {'route': 'parakeet', 'reason': 'gpu:probed', 'lid_probes': 1, 'gpu_refused': False},
        },
    ]
    (run / 'story' / 'result.json').write_text(json.dumps({'audio': {'recordings': rows}}))
    out = compare_metrics.stt_routing_metrics(Path(run))
    assert out['gpu_refused_recordings'] == 1 and out['vendor_at_admission_recordings'] == 1
    assert out['lid_probes'] == 2 and out['recordings'] == 3


# --- A scenario's route expectation is checked when the scenario is loaded ---------------------------------------


def _route_scenario(**fields):
    fill = [{'fill': [0, 40], 'every': 4, 'words': 10}]
    return {
        'name': 'route_expectation',
        'origins': [{'id': 'O'}],
        'recordings': [
            {'id': 'B', 'origin': 'O', 'session': 'S1', 'audio': [0, 40], 'transcript_at': 90, 'speech': fill}
        ],
        'expect': [{'label': 'routed', 'recording': 'B', **fields}],
    }


def test_a_scenario_route_expectation_names_one_of_the_routing_values():
    from testing.pipeline_lab.scenario.spec import ROUTE_NAMES, ScenarioError, parse_scenario

    # The parser is stdlib only, so it keeps its own copy of the three names; this pins the copy.
    assert ROUTE_NAMES == (PARAKEET, MULTILINGUAL, routing.MIXED)
    for name in ROUTE_NAMES:
        check = parse_scenario(_route_scenario(route=name, route_reason='gpu:pinned')).checks[0]
        assert check.fields == {'route': name, 'route_reason': 'gpu:pinned'}
    # A misspelt or malformed route fails when the scenario is loaded, not as a run-time check mismatch.
    for bad in ('vendor', 'Parakeet', 'multi', '', None, 3, ['parakeet']):
        with pytest.raises(ScenarioError, match=r'expect\[0\]\.route: one of'):
            parse_scenario(_route_scenario(route=bad))
    for bad in ('', 3):
        with pytest.raises(ScenarioError, match=r'expect\[0\]\.route_reason: a route reason'):
            parse_scenario(_route_scenario(route_reason=bad))


def test_modulate_prices_default_configured_missing_and_invalid(monkeypatch, tmp_path):
    from testing.pipeline_lab.cassette import adapters

    monkeypatch.delenv('FINOPS_CONFIG_DIR', raising=False)
    assert adapters._load_modulate_prices() == adapters._DEFAULT_MODULATE_PRICES

    monkeypatch.setenv('FINOPS_CONFIG_DIR', str(tmp_path))
    with pytest.raises(FileNotFoundError):
        adapters._load_modulate_prices()

    prices = {'batch_stt': {'micro_usd_per_hour': 20000}, 'lid': {'micro_usd_per_hour': 5000}}
    (tmp_path / 'modulate_prices.json').write_text(json.dumps(prices))
    assert adapters._load_modulate_prices() == prices

    for bad in ({'batch_stt': {'micro_usd_per_hour': 0}, 'lid': {'micro_usd_per_hour': 1}}, {'lid': {}}, []):
        (tmp_path / 'modulate_prices.json').write_text(json.dumps(bad))
        with pytest.raises(ValueError):
            adapters._load_modulate_prices()
