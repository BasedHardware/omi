"""Live language prior, dark routing, and bounded conformance telemetry."""

import asyncio
from types import SimpleNamespace

import pytest

from config.stt_provider_policy import SONIOX_PROVIDER
from tests.unit.fixtures.live_stt_registry import enabled_live_targets
from utils.stt import language_policy
from utils.stt import streaming as st
from utils.stt.language_policy import (
    MAX_DETECTION_CHARS,
    MAX_PENDING_DETECTIONS,
    LiveLanguageObservations,
    LiveLanguageProfile,
    classify_output,
    hintable_allocation,
    learned_expected,
    observe_live_segments,
    record_live_connection,
    soniox_hints,
)
from utils.stt.live_metrics import LANGUAGE_CONSTRAINT, OUTPUT_LANGUAGE_SEGMENTS
from utils.stt.live_rollout import window_allocation
from utils.stt.provider_resilience import ProviderCircuitBreaker


@pytest.mark.parametrize(
    'language,multi,expected,group',
    [
        ('pt-BR', True, ('pt', 'en'), 'non_en'),
        ('pt', False, ('pt',), 'non_en'),
        ('en-US', True, ('en',), 'en'),
        ('multi', True, (), 'unknown'),
        ('', False, (), 'unknown'),
    ],
)
def test_session_profile(monkeypatch, language, multi, expected, group):
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '100')
    profile = LiveLanguageProfile.create(language, multi=multi, uid='stable-user')
    assert (profile.expected, profile.primary_group) == (expected, group)
    assert profile.arm == ('hintable' if multi and group == 'non_en' else 'na')


def test_english_only_learned_sessions_remain_english_only(monkeypatch):
    monkeypatch.setenv('STT_LEARNED_LANGUAGE_PROFILE', 'true')
    sessions = [{'en': 10}] * 3
    profile = LiveLanguageProfile.create('en', multi=True, uid='u', learned_sessions=sessions)
    assert (profile.primary, profile.expected, profile.primary_group, profile.source) == (
        'en',
        ('en',),
        'en',
        'learned',
    )
    assert classify_output('hello', profile, 'en') == ('in_profile', 'en')
    assert classify_output('hola', profile, 'es') == ('out_of_profile', 'es')
    assert soniox_hints('multi', profile) == ['en']


def test_hash_allocation_is_stable_and_dark_by_default(monkeypatch):
    monkeypatch.delenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', raising=False)
    assert not hintable_allocation('u')
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '25')
    allocation = [hintable_allocation(str(i)) for i in range(1000)]
    assert allocation == [hintable_allocation(str(i)) for i in range(1000)]
    assert 200 < sum(allocation) < 300
    assert not hintable_allocation(None)


def test_hintable_bucket_has_an_independent_salt(monkeypatch):
    monkeypatch.setenv('STT_CONNECT_ORDER_FROM_CONFIG', 'true')
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '50')
    monkeypatch.setenv('PARAKEET_WINDOW_ALLOCATION_PERCENT', '50')
    assert any(hintable_allocation(str(uid)) != window_allocation(str(uid)) for uid in range(100))


@pytest.mark.parametrize('surface', ['multi_channel', 'custom_stt', 'byok'])
def test_out_of_scope_sessions_keep_the_existing_selection_and_hints(monkeypatch, surface):
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '100')
    monkeypatch.setenv('SONIOX_API_KEY', 'local-test-key')
    monkeypatch.setattr(st, 'stt_service_models', ['modulate-velma-2', 'soniox'])
    profile = LiveLanguageProfile.create('pt', multi=True, uid=surface, in_scope=False)
    assert profile.arm == 'na'
    assert st.get_stt_service_for_language('pt', language_profile=profile)[0] == st.STTService.modulate
    assert soniox_hints('multi', profile) == []


def test_hint_vocabulary_filters_each_code_and_preserves_identification(monkeypatch):
    profile = LiveLanguageProfile.create('mt', multi=True, uid='u')
    assert soniox_hints('multi', profile) == ['en']


def test_soniox_hints_expand_equivalents_with_deduplication_and_cap():
    hindi = LiveLanguageProfile.create('hi', multi=True, uid='u')
    assert soniox_hints('multi', hindi) == ['hi', 'en', 'ur']

    duplicate = LiveLanguageProfile('hi', ('hi', 'ur', 'en'), 'non_en', 'control', True)
    assert soniox_hints('multi', duplicate) == ['hi', 'en', 'ur']

    serbian = LiveLanguageProfile.create('sr', multi=True, uid='u')
    hints = soniox_hints('multi', serbian)
    assert hints == ['sr', 'en', 'hr']
    assert len(hints) <= 3

    # Learned languages and English keep their expected order ahead of aliases.
    learned_serbian = LiveLanguageProfile('sr', ('sr', 'pt', 'en'), 'non_en', 'control', True, source='learned')
    assert soniox_hints('multi', learned_serbian) == ['sr', 'pt', 'en']

    learned_gujarati = LiveLanguageProfile('hi', ('hi', 'gu', 'en'), 'non_en', 'control', True, source='learned')
    assert soniox_hints('multi', learned_gujarati) == ['hi', 'gu', 'en']

    learned = LiveLanguageProfile('pt', ('pt', 'hi', 'en'), 'non_en', 'control', True, source='learned')
    assert soniox_hints('multi', learned) == ['pt', 'hi', 'en']


def test_single_language_and_out_of_scope_hints_keep_the_declared_code():
    single = LiveLanguageProfile.create('ur', multi=False, uid='u')
    out_of_scope = LiveLanguageProfile.create('ur', multi=True, uid='u', in_scope=False)
    assert soniox_hints('ur', single) == ['ur']
    assert soniox_hints('ur', out_of_scope) == ['ur']


def test_soniox_equivalent_hints_filter_the_provider_vocabulary(monkeypatch):
    monkeypatch.setattr('utils.stt.language_policy.soniox_accepts_language_hint', lambda code: code in {'hi', 'en'})
    profile = LiveLanguageProfile.create('hi', multi=True, uid='u')
    assert soniox_hints('multi', profile) == ['hi', 'en']


def test_learned_thresholds_cap_and_hint_vocabulary(monkeypatch):
    assert learned_expected('en', [{'pt': 8, 'en': 2}, {'pt': 8, 'en': 2}]) == ()
    assert learned_expected('en', [{'pt': 10}, {'en': 10}, {'en': 10}]) == ('en',)
    sessions = [{'pt': 7, 'en': 2, 'es': 1, 'mt': 4}] * 3
    assert learned_expected('en', sessions) == ('pt', 'en')
    assert learned_expected('fr', [{'pt': 4, 'es': 3, 'de': 2, 'en': 1}] * 3) == ('fr', 'pt', 'en')
    assert learned_expected('en', [{'pt': 7, 'en': 3}] * 3) == ('pt', 'en')
    assert learned_expected('en', [{'pt': 9, 'en': 1}] * 3) == ('pt', 'en')
    assert learned_expected('en', [{'pt': 9, 'en': 0}] * 3) == ('pt',)


def test_learned_language_equivalents_share_one_profile_slot():
    sessions = [{'hi': 4, 'ur': 4, 'en': 2}] * 3
    assert learned_expected('en', sessions) == ('hi', 'en')


def test_english_primary_uses_learned_non_en_arm_and_flag_off(monkeypatch):
    sessions = [{'pt': 7, 'en': 3}] * 3
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '100')
    monkeypatch.setenv('STT_LEARNED_LANGUAGE_PROFILE', 'true')
    learned = LiveLanguageProfile.create('en', multi=True, uid='u', learned_sessions=sessions)
    assert (learned.expected, learned.primary_group, learned.arm, learned.source) == (
        ('pt', 'en'),
        'non_en',
        'hintable',
        'learned',
    )
    assert soniox_hints('multi', learned) == ['pt', 'en']
    monkeypatch.setenv('STT_LEARNED_LANGUAGE_PROFILE', 'false')
    declared = LiveLanguageProfile.create('en', multi=True, uid='u', learned_sessions=sessions)
    assert (declared.expected, declared.primary_group, declared.arm, declared.source) == (
        ('en',),
        'en',
        'na',
        'declared',
    )
    assert soniox_hints('multi', declared) == ['en']


@pytest.mark.parametrize('configured_order', ['true', 'false'])
def test_hintable_arm_prefers_soniox_but_respects_exclude_key_and_breaker(monkeypatch, configured_order):
    monkeypatch.setenv('STT_CONNECT_ORDER_FROM_CONFIG', configured_order)
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '100')
    monkeypatch.setenv('SONIOX_API_KEY', 'local-test-key')
    monkeypatch.setattr(st, 'stt_service_models', ['modulate-velma-2', 'soniox'])
    circuit = ProviderCircuitBreaker(failure_threshold=1, cooldown_seconds=30)
    monkeypatch.setattr(st, '_soniox_circuit', circuit)
    profile = LiveLanguageProfile.create('pt', multi=True, uid='u')
    selected = lambda **kwargs: st.get_stt_service_for_language('pt', language_profile=profile, **kwargs)[0]
    assert selected() == st.STTService.soniox
    assert selected(exclude=frozenset({SONIOX_PROVIDER})) == st.STTService.modulate
    monkeypatch.setenv('SONIOX_API_KEY', '')
    assert selected() == st.STTService.modulate
    monkeypatch.setenv('SONIOX_API_KEY', 'local-test-key')
    circuit.record_failure()
    assert selected() == st.STTService.modulate
    account_circuit = ProviderCircuitBreaker(failure_threshold=1, cooldown_seconds=30)
    monkeypatch.setattr(st, '_soniox_circuit', account_circuit)
    account_circuit.record_account_rejection()
    assert selected() == st.STTService.modulate
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '0')
    control = LiveLanguageProfile.create('pt', multi=True, uid='u')
    assert control.arm == 'control'
    assert st.get_stt_service_for_language('pt', language_profile=control)[0] == st.STTService.modulate


def test_hintable_arm_respects_provider_enablement(monkeypatch):
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '100')
    monkeypatch.setenv('SONIOX_API_KEY', 'local-test-key')
    monkeypatch.setattr(st, 'stt_service_models', ['modulate-velma-2', 'soniox'])
    monkeypatch.setattr(language_policy, 'provider_is_enabled', lambda provider, _surface: provider != SONIOX_PROVIDER)
    profile = LiveLanguageProfile.create('pt', multi=True, uid='u')
    assert st.get_stt_service_for_language('pt', language_profile=profile)[0] == st.STTService.modulate


def test_explicit_parakeet_preference_keeps_existing_fallback_order(monkeypatch):
    monkeypatch.setenv('STT_NON_EN_MULTI_PREFER_HINTABLE_PERCENT', '100')
    monkeypatch.setenv('SONIOX_API_KEY', 'local-test-key')
    monkeypatch.setenv('HOSTED_PARAKEET_API_URL', 'http://local-test.invalid')
    monkeypatch.setattr(st, 'stt_service_models', ['modulate-velma-2', 'soniox', 'parakeet'])
    profile = LiveLanguageProfile.create('pt', multi=True, uid='u')
    # This auto-detect request is outside Parakeet's vocabulary, so the
    # existing preference path falls through to Velma rather than Soniox.
    assert (
        st.get_stt_service_for_language('pt', language_profile=profile, preferred_service='parakeet')[0]
        == st.STTService.modulate
    )


@pytest.mark.parametrize('configured_order', [True, False])
@pytest.mark.asyncio
async def test_failed_preferred_soniox_falls_into_normal_chain(monkeypatch, configured_order):
    enabled_live_targets(monkeypatch)
    monkeypatch.setattr('utils.stt.provider_resilience.STT_FALLBACK_LIVENESS_GRACE_SECONDS', 0)
    monkeypatch.setattr(st, 'stt_service_models', ['modulate-velma-2', 'soniox'])
    monkeypatch.setattr(st, '_soniox_circuit', ProviderCircuitBreaker(failure_threshold=2, cooldown_seconds=30))
    calls = []

    async def soniox():
        calls.append('soniox')
        raise RuntimeError('unavailable')

    async def modulate():
        calls.append('modulate')
        return SimpleNamespace(is_connection_dead=False, finish=lambda: None)

    _, actual = await st.connect_stt_socket_with_fallback(
        primary_service=st.STTService.soniox,
        connect_primary=soniox,
        connect_modulate=modulate,
        use_config=configured_order,
    )
    assert actual == st.STTService.modulate
    assert calls == ['soniox', 'modulate']


def test_classification_prefers_provider_language_and_keeps_short_segments_unknown(monkeypatch):
    profile = LiveLanguageProfile.create('pt', multi=True, uid='u')
    assert classify_output('a', profile, 'pt') == ('in_profile', 'pt')
    assert classify_output('a', profile, 'it') == ('out_of_profile', 'it')
    assert classify_output('a', profile, 'es') == ('out_of_profile', 'es')
    spanish = LiveLanguageProfile.create('es', multi=True, uid='u')
    assert classify_output('a', spanish, 'pt') == ('out_of_profile', 'pt')
    assert classify_output('a', profile, 'pt-BR') == ('in_profile', 'pt')
    hindi = LiveLanguageProfile.create('hi', multi=True, uid='u')
    urdu = LiveLanguageProfile.create('ur', multi=True, uid='u')
    assert classify_output('a', hindi, 'ur') == ('in_profile', 'hi')
    assert classify_output('a', urdu, 'hi') == ('in_profile', 'hi')
    zh = LiveLanguageProfile.create('zh-CN', multi=True, uid='u')
    assert classify_output('a', zh, 'zh-cn') == ('in_profile', 'zh')
    assert classify_output('a', profile) == ('undetermined', None)
    monkeypatch.setattr('utils.stt.language_policy.detect_langs', lambda _: [SimpleNamespace(lang='it', prob=0.99)])
    assert classify_output('a' * 24, profile) == ('out_of_profile', 'it')
    monkeypatch.setattr('utils.stt.language_policy.detect_langs', lambda _: [SimpleNamespace(lang='it', prob=0.80)])
    assert classify_output('a' * 24, profile) == ('undetermined', None)
    seen = []
    monkeypatch.setattr(
        'utils.stt.language_policy.detect_langs',
        lambda value: (seen.append(value), [SimpleNamespace(lang='pt-br', prob=0.99)])[1],
    )
    assert classify_output('a' * 1000, profile) == ('in_profile', 'pt')
    assert len(seen[0]) == MAX_DETECTION_CHARS
    unknown = LiveLanguageProfile.create('multi', multi=True, uid='u')
    assert classify_output('a' * 30, unknown, 'it') == ('undetermined', None)


def test_unknown_primary_can_learn_when_enabled(monkeypatch):
    monkeypatch.setenv('STT_LEARNED_LANGUAGE_PROFILE', 'true')
    unknown = LiveLanguageProfile.create('multi', multi=True, uid='u')
    assert classify_output('a' * 30, unknown, 'it') == ('undetermined', 'it')


def test_unknown_primary_learning_stays_out_of_scope(monkeypatch):
    monkeypatch.setenv('STT_LEARNED_LANGUAGE_PROFILE', 'true')
    out_of_scope = LiveLanguageProfile.create('multi', multi=True, uid='u', in_scope=False)
    single_language = LiveLanguageProfile.create('multi', multi=False, uid='u')
    assert classify_output('a' * 30, out_of_scope, 'it') == ('undetermined', None)
    assert classify_output('a' * 30, single_language, 'it') == ('undetermined', None)


@pytest.mark.asyncio
async def test_metric_labels_and_ephemeral_language_metadata(monkeypatch):
    monkeypatch.setattr('utils.stt.language_policy.detect_langs', lambda _: [SimpleNamespace(lang='it', prob=0.99)])
    profile = LiveLanguageProfile.create('pt', multi=True, uid='u')
    observations = LiveLanguageObservations(profile)
    constraint = LANGUAGE_CONSTRAINT.labels('soniox', 'hinted', 'non_en', profile.arm)
    out = OUTPUT_LANGUAGE_SEGMENTS.labels('soniox', 'non_en', profile.arm, 'out_of_profile', 'declared')
    before_constraint, before_out = constraint._value.get(), out._value.get()
    observations.connected('soniox', 'multi')
    segment = {'text': 'a' * 24, '_provider_language': 'it'}
    observations.observe(segment, 'soniox', lambda coro, name: asyncio.create_task(coro, name=name))
    assert '_provider_language' not in segment
    observations.observe({'text': 'a' * 24}, 'soniox', lambda coro, name: asyncio.create_task(coro, name=name))
    await observations.summarize()
    assert constraint._value.get() == before_constraint + 1
    assert out._value.get() == before_out + 2
    assert observations.counts['out_of_profile'] == 2
    assert observations.language_counts == {'it': 2}


@pytest.mark.asyncio
async def test_out_code_summary_and_learning_counts_use_canonical_codes(monkeypatch):
    from utils.stt import language_policy

    observations = LiveLanguageObservations(LiveLanguageProfile.create('hi', multi=True, uid='u'))
    observations._record('soniox', ('out_of_profile', 'ur'))
    observations._record('soniox', ('in_profile', 'hi'))
    assert observations.out_codes == {'hi': 1}
    assert observations.language_counts == {'hi': 2}

    summaries = []
    monkeypatch.setattr(language_policy.logger, 'info', lambda message, *args: summaries.append(message % args))
    await observations.summarize()
    assert len(summaries) == 1
    assert 'top_out_code=hi' in summaries[0]


@pytest.mark.asyncio
async def test_failed_learning_write_does_not_break_summary(monkeypatch):
    monkeypatch.setenv('STT_LEARNED_LANGUAGE_PROFILE', 'true')
    monkeypatch.setattr(
        'utils.stt.language_policy.append_live_language_session', lambda *_: (_ for _ in ()).throw(RuntimeError())
    )
    spawned = []
    start_background_task = language_policy.start_background_task

    def capture_background_task(coro, *, name):
        task = start_background_task(coro, name=name)
        spawned.append(task)
        return task

    monkeypatch.setattr(language_policy, 'start_background_task', capture_background_task)
    observations = LiveLanguageObservations(LiveLanguageProfile.create('en', multi=True, uid='u'))
    observations._record('soniox', ('in_profile', 'en'))
    await observations.summarize('u')
    assert len(spawned) == 1
    # summarize schedules persistence and returns without waiting for the write.
    assert not spawned[0].done()
    await asyncio.wait_for(spawned[0], timeout=1.0)
    assert observations.telemetry_failure_logged


@pytest.mark.asyncio
async def test_invalid_provider_code_uses_the_off_loop_detector(monkeypatch):
    monkeypatch.setattr('utils.stt.language_policy.detect_langs', lambda _: [SimpleNamespace(lang='it', prob=0.99)])
    observations = LiveLanguageObservations(LiveLanguageProfile.create('pt', multi=True, uid='u'))
    spawned = []

    def spawn(coro, name):
        spawned.append(name)
        return asyncio.create_task(coro, name=name)

    segment = {'text': 'a' * 24, '_provider_language': 'unbounded-provider-value'}
    observations.observe(segment, 'soniox', spawn)
    await observations.summarize()
    assert spawned == ['stt_language_detect']
    assert observations.counts['out_of_profile'] == 1


def test_client_provider_label_cannot_expand_metric_cardinality():
    observations = LiveLanguageObservations(LiveLanguageProfile.create('pt', multi=True, uid='u'))
    host = SimpleNamespace(
        use_custom_stt=False,
        language_observations=observations,
        stt_language='multi',
        spawn=None,
    )
    record_live_connection(host, 'arbitrary-client-string')
    observe_live_segments(host, [{'text': 'a', '_provider_language': 'it'}], 'arbitrary-client-string')
    assert observations.providers == {'other'}
    assert observations.counts['out_of_profile'] == 1
    host.use_custom_stt = True
    unobserved = {'text': 'a', '_provider_language': 'it'}
    observe_live_segments(host, [unobserved], 'arbitrary-client-string')
    assert observations.counts['out_of_profile'] == 1
    assert '_provider_language' not in unobserved
    host.use_custom_stt, host.language_observations = False, None
    unobserved = {'text': 'a', '_provider_language': 'it'}
    observe_live_segments(host, [unobserved], 'soniox')
    assert '_provider_language' not in unobserved


def test_telemetry_failure_cannot_abort_segment_delivery():
    observations = LiveLanguageObservations(LiveLanguageProfile.create('pt', multi=True, uid='u'))
    host = SimpleNamespace(
        use_custom_stt=False,
        language_observations=observations,
        stt_language='multi',
        spawn=lambda _coro, name: (_ for _ in ()).throw(RuntimeError(name)),
    )
    segment = {'text': 'a' * 24, '_provider_language': 'invalid-code'}
    observe_live_segments(host, [segment], 'soniox')
    assert segment == {'text': 'a' * 24}


def test_full_detector_queue_records_one_undetermined_segment():
    observations = LiveLanguageObservations(LiveLanguageProfile.create('pt', multi=True, uid='u'))
    observations.pending.update(object() for _ in range(MAX_PENDING_DETECTIONS))
    segment = {'text': 'a' * 24}
    observations.observe(segment, 'soniox', lambda _coro, name: pytest.fail(f'unexpected spawn: {name}'))
    assert observations.counts == {'undetermined': 1}


@pytest.mark.parametrize('enabled', [False, True])
def test_recorded_multilingual_hint_arm_keeps_its_policy_hash_and_hints(enabled):
    from dataclasses import replace
    from config.policy.listen import current_listen_policy, resolve_listen_policy, ListenSessionPolicy

    original = replace(resolve_listen_policy('synthetic'), multi_language_hints=enabled)
    recorded = ListenSessionPolicy.from_dict(original.to_dict())
    assert recorded.policy_id == original.policy_id
    token = current_listen_policy.set(recorded)
    try:
        profile = LiveLanguageProfile.create('pt', multi=True, uid='synthetic')
        assert soniox_hints('multi', profile) == (['pt', 'en'] if enabled else [])
    finally:
        current_listen_policy.reset(token)


def test_provider_metadata_reports_conformance_but_only_long_text_votes():
    observations = LiveLanguageObservations(LiveLanguageProfile.create('en', multi=True, uid='u'))
    for text in ('え', '語' * 23 + '!', '語' * 24):
        observations.observe({'text': text, '_provider_language': 'ja'}, 'soniox', None)
    assert observations.out_codes == {'ja': 3}
    assert observations.language_counts == {'ja': 1}


def test_conversation_majority_keeps_primary_and_changes_only_on_sustained_speech():
    state = SimpleNamespace(current='first')
    profile = LiveLanguageProfile.create('en-US', multi=True, uid='u', current_conversation_id=lambda: state.current)
    observations = LiveLanguageObservations(profile)

    def final(code, text='sample', owner='first'):
        segment = {'text': text, '_provider_language': code, '_conversation_id': owner}
        observations.observe(segment, 'soniox', None)
        assert segment == {'text': text, '_conversation_id': owner}

    for _ in range(4):
        final('ru-RU')
    final('ja', 'はい')
    assert soniox_hints('multi', profile) == ['en']
    final('ru')
    assert soniox_hints('multi', profile) == ['en', 'ru']
    for _ in range(3):
        final('es')
    assert soniox_hints('multi', profile) == ['en', 'ru', 'es']
    for _ in range(6):
        final('es')
    assert soniox_hints('multi', profile) == ['en', 'es']
    assert profile.expected == ('en',)
    assert not observations.language_counts  # short words never enter the learned account profile
    state.current = 'second'
    assert soniox_hints('multi', profile) == ['en']
    for _ in range(9):
        final('es')  # delayed from first
        final('es', owner=None)  # no capture proof
    final('es', owner='second')
    assert soniox_hints('multi', profile) == ['en']


def test_undetermined_words_age_the_vote_without_promoting_noise():
    profile = LiveLanguageProfile.create('multi', multi=True, uid='u', current_conversation_id=lambda: 'active')
    observations = LiveLanguageObservations(profile)
    for _ in range(9):
        observations.observe({'text': 'a', '_provider_language': 'es', '_conversation_id': 'active'}, 'soniox', None)
    assert soniox_hints('multi', profile) == []
    for code in ('ur', 'hi', 'ur', 'hi', 'ur', 'hi', 'ur'):
        observations.observe(
            {'text': 'sample', '_provider_language': code, '_conversation_id': 'active'}, 'soniox', None
        )
    assert soniox_hints('multi', profile) == ['hi', 'ur']
    for code in ('xx', 'multi', None, {}, 'und', None, None, None, None):
        observations.observe(
            {'text': 'sample', '_provider_language': code, '_conversation_id': 'active'}, 'soniox', None
        )
    assert soniox_hints('multi', profile) == []


@pytest.mark.parametrize('multi,in_scope', [(False, True), (True, False)])
def test_language_votes_exclude_single_and_unmanaged_sessions(multi, in_scope):
    profile = LiveLanguageProfile.create(
        'en', multi=multi, uid='u', in_scope=in_scope, current_conversation_id=lambda: 'a'
    )
    assert profile.conversation is None
    assert soniox_hints('multi' if multi else 'en', profile) == ([] if multi else ['en'])
