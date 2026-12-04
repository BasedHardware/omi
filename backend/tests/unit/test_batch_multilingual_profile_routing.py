"""A multi-language user whose own live speech shows a language Parakeet cannot transcribe is classified on audio.

The conversation's supported pin (usually the app language, 'en') is not capability proof for that user:
the sampled LID path decides instead of admitting the upload straight to Parakeet.
"""

from unittest.mock import Mock

import pytest

from config.batch_pipeline_language import (
    MULTILINGUAL_PROFILE,
    PROFILE_FIELD,
    batch_admission_language,
    multilingual_profile_routing_enabled,
    profile_speaks_unsupported,
)

# Shape of a real multilingual owner's rolling projection: Mandarin is classified 'ja' by live STT, plus 'vi'.
MULTILINGUAL = [
    {'en': 8, 'vi': 1},
    {'ja': 33},
    {'en': 4, 'ja': 21},
    {'en': 172, 'vi': 1},
    {'en': 17, 'ja': 30},
    {'vi': 28},
]
# English speaker with classifier noise: stray single segments never reach the per-session floor.
ENGLISH_WITH_NOISE = [{'en': 172, 'vi': 1}, {'en': 99, 'de': 2}, {'en': 45, 'vi': 1}, {'ja': 1}, {'ja': 1}]
# European languages are Parakeet's own; a German/English speaker keeps Parakeet.
EUROPEAN = [{'en': 40, 'de': 60}, {'de': 80}, {'fr': 50, 'en': 10}]


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.delenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', raising=False)


def multi_user(sessions):
    return {'language': 'en', 'transcription_preferences': {'single_language_mode': False}, PROFILE_FIELD: sessions}


@pytest.mark.parametrize(
    'sessions, expected',
    [
        (MULTILINGUAL, True),
        (ENGLISH_WITH_NOISE, False),
        (EUROPEAN, False),
        ([], False),
        (None, False),
        ('not-a-list', False),
        ([{'ja': 33}], False),  # one session is not a pattern
        ([{'ja': 9}, {'ja': 9}], False),  # under the per-session segment floor
        ([{'en': 100, 'zh': 15}, {'en': 100, 'zh': 15}], False),  # under the per-session share
        ([{'en': 40, 'zh': 15}, {'en': 40, 'zh': 15}], True),
        ([{'zh': 'many'}, {'zh': True}, {7: 30}, 'row'], False),  # malformed rows count as nothing
        ([{'und': 30}, {'und': 30}], False),  # an unknown language is not evidence
        ([{'und': 80, 'zh': 15}, {'und': 80, 'zh': 15}], True),  # nor does it dilute the share
        ([{'und': 10, 'en': 80, 'zh': 15}, {'en': 80, 'zh': 15}], False),
        # canonical 'sr' stands for Serbian, Croatian and Bosnian: ambiguous, so it is checked on audio
        ([{'sr': 30}, {'sr': 30}], True),
        ([{'sr': 30}, {'bs': 30}], True),
        ([{'hi': 30}, {'ko': 30}], True),
    ],
)
def test_profile_speaks_unsupported(sessions, expected):
    assert profile_speaks_unsupported({PROFILE_FIELD: sessions}) is expected


def test_multilingual_profile_does_not_trust_the_en_pin():
    assert batch_admission_language(multi_user(MULTILINGUAL), {'language': 'en'}) == (None, MULTILINGUAL_PROFILE)


@pytest.mark.parametrize('sessions', [ENGLISH_WITH_NOISE, EUROPEAN, None])
def test_other_multi_language_users_keep_the_pinned_route(sessions):
    assert batch_admission_language(multi_user(sessions), {'language': 'en'}) == ('en', None)


def test_single_language_mode_is_an_explicit_choice_and_wins():
    user = {**multi_user(MULTILINGUAL), 'transcription_preferences': {'single_language_mode': True}}
    assert batch_admission_language(user, {'language': 'en'}) == ('en', None)


def test_known_unsupported_conversation_is_unchanged():
    assert batch_admission_language(multi_user(MULTILINGUAL), {'language': 'zh'}) == (
        None,
        'known_unsupported_language',
    )


def test_the_admission_exclusion_kill_switch_also_trusts_the_pin(monkeypatch):
    from config.batch_pipeline_language import pin_untrusted

    user = multi_user(MULTILINGUAL)
    assert pin_untrusted(user)
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'false')
    assert not pin_untrusted(user)


@pytest.mark.parametrize(
    'value, enabled', [(None, True), ('true', True), ('', True), ('false', False), ('FALSE', False)]
)
def test_kill_switch(monkeypatch, value, enabled):
    if value is not None:
        monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', value)
    assert multilingual_profile_routing_enabled() is enabled
    expected = (None, MULTILINGUAL_PROFILE) if enabled else ('en', None)
    assert batch_admission_language(multi_user(MULTILINGUAL), {'language': 'en'}) == expected


@pytest.mark.parametrize(
    'switch, inherit, expected',
    [(None, True, None), ('false', True, 'en'), (None, False, None), ('false', False, None)],
)
def test_profile_inherited_language_is_the_one_rule_for_serving_and_shadow_intake(
    monkeypatch, switch, inherit, expected
):
    from config.batch_pipeline_language import profile_inherited_language
    from utils.batch_pipeline import intake, shadow_intake

    if switch is not None:
        monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', switch)
    assert profile_inherited_language({'language': 'en'}, multi_user(MULTILINGUAL), inherit) == expected
    # Both stages call this helper rather than their own copy.
    assert intake.profile_inherited_language is profile_inherited_language
    assert shadow_intake.profile_inherited_language is profile_inherited_language


# --- Experiment declared_unsupported_language_route: an unsupported declaration is kept -----------------------
#
# The rule above exists because a supported pin is usually the app language. A declared Japanese is not a
# claim that Parakeet can transcribe the audio, so dropping it only sends the upload to the GPU to be refused.

FLAG = 'declared_unsupported_language_route'


def profile_user(language, sessions=MULTILINGUAL, single=False):
    return {
        'language': language,
        'transcription_preferences': {'single_language_mode': single},
        PROFILE_FIELD: sessions,
    }


def main_declared_language(target, user):
    """``_declared_language`` as it is on main (PR 26431), copied here as the flag-off reference."""
    from config.batch_pipeline_language import pin_untrusted
    from config.stt_provider_policy import normalized_stt_language

    if pin_untrusted(user):
        return 'multi'
    return normalized_stt_language(target.get('language') or user.get('language'))


def main_inherited_language(target, user, inherit):
    """``profile_inherited_language`` as it is on main (PR 26431), copied here as the flag-off reference."""
    from config.batch_language_recovery import inherited_language
    from config.batch_pipeline_language import pin_untrusted

    if not inherit or pin_untrusted(user):
        return None
    return inherited_language(target.get('language'), user.get('language'))


@pytest.fixture
def flag(monkeypatch):
    """The experiment's rule: ``flag.admit(uid)`` admits an account; reads and warms are recorded."""
    from types import SimpleNamespace

    from config import reliability_experiments

    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    state = SimpleNamespace(admitted=set(), reads=[], warmed=[], events=[])

    def resolver(key, uid):
        state.reads.append((key, uid))
        state.events.append('read')
        return key == FLAG and uid in state.admitted

    async def warmer(uid):
        state.warmed.append(uid)
        state.events.append('warm')

    monkeypatch.setattr(reliability_experiments, '_resolver', resolver)
    monkeypatch.setattr(reliability_experiments, '_warmer', warmer)
    state.admit = state.admitted.add
    return state


DECLARATIONS = [
    # conversation, user, the declaration when it is a known language Parakeet cannot serve
    (None, 'ja', 'ja'),
    ('', 'ja', 'ja'),
    ('multi', 'ja', 'ja'),
    ('auto', 'ko-KR', 'ko'),
    ('xx', 'zh_CN', 'zh'),
    ('ja', 'en', 'ja'),  # the conversation outranks the user
    ('en', 'ja', None),  # ... also when it is the supported one: this stays PR 26431's case
    ('hr', 'sr', None),  # Croatian is Parakeet's
    ('sr', 'en', 'sr'),  # Serbian is not: the ambiguous canonical code is only a profile matter
    (None, 'sr', 'sr'),
    (None, 'en', None),
    (None, 'multi', None),
    (None, None, None),
    ('und', 'unknown', None),
    (None, 'japanese', None),  # an unrecognised string declares nothing
    (3, ['ja'], None),
]


@pytest.mark.parametrize('conversation, user_language, expected', DECLARATIONS)
def test_declared_unsupported_language(conversation, user_language, expected):
    from config.batch_pipeline_language import declared_unsupported_language

    assert declared_unsupported_language({'language': conversation}, {'language': user_language}) == expected


def test_declared_unsupported_language_is_the_admission_rule_for_every_known_code():
    # No language list of its own: for every code a recogniser knows, and for junk, the helper agrees with
    # batch_admission_language's known_unsupported_language (and so with the route resolve_route gives it).
    from config.batch_pipeline_language import declared_unsupported_language
    from config.stt_provider_policy import MODULATE_SUPPORTED_LANGUAGES, PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL
    from utils.batch_pipeline.provider_stt_admission import resolve_route

    codes = set(MODULATE_SUPPORTED_LANGUAGES)
    for supported in PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL.values():
        codes |= set(supported)
    codes |= {'', 'multi', 'auto', 'und', 'unknown', 'xx', 'japanese'}
    kept = set()
    for code in sorted(codes):
        for target, user in (
            ({'language': code}, {}),
            ({}, {'language': code}),
            ({'language': code}, {'language': 'en'}),
        ):
            declared = declared_unsupported_language(target, user)
            reason = batch_admission_language(user, target)[1]
            assert (declared is not None) == (reason == 'known_unsupported_language'), code
            if declared is not None:
                kept.add(declared)
                assert resolve_route(declared).stt_route == 'provider'
                assert resolve_route(declared).provider_reason == 'unsupported_language'
    assert {'ja', 'ko', 'zh', 'hi', 'sr'} <= kept and not kept & {'en', 'de', 'hr', 'multi', ''}


@pytest.mark.asyncio
async def test_kept_only_for_an_admitted_profile_user_with_an_unsupported_declaration(flag):
    from config.batch_pipeline_language import unsupported_declaration_kept

    flag.admit('on')
    assert await unsupported_declaration_kept({}, profile_user('ja'), 'on') is True
    assert await unsupported_declaration_kept({'language': 'ja'}, profile_user('en'), 'on') is True
    # Not admitted: the rule is read and answers no.
    assert await unsupported_declaration_kept({}, profile_user('ja'), 'off') is False
    assert flag.reads == [(FLAG, 'on'), (FLAG, 'on'), (FLAG, 'off')]
    # The account's rules are learned before each read, so a first upload in a process is not missed.
    assert flag.warmed == ['on', 'on', 'off'] and flag.events == ['warm', 'read'] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'target, user',
    [
        ({'language': 'en'}, profile_user('ja')),  # supported conversation pin: PR 26431's case, classified on audio
        ({}, profile_user('en')),  # supported declaration
        ({}, profile_user('multi')),  # nothing declared
        ({}, profile_user('ja', sessions=ENGLISH_WITH_NOISE)),  # no profile hits: the declaration was never dropped
        ({}, profile_user('ja', sessions=None)),
        ({}, profile_user('ja', single=True)),  # single-language mode is an explicit choice and is trusted
        ({'language': 'hr'}, profile_user('sr', sessions=[{'sr': 30}, {'sr': 30}])),
    ],
)
async def test_every_other_upload_never_reads_the_experiment(flag, target, user):
    from config.batch_pipeline_language import unsupported_declaration_kept

    flag.admit('on')
    assert await unsupported_declaration_kept(target, user, 'on') is False
    assert flag.reads == [] and flag.warmed == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'switch', ['BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED']
)
async def test_either_kill_switch_of_the_profile_rule_leaves_nothing_to_keep(monkeypatch, flag, switch):
    # With the profile rule off the declaration is trusted for everyone, as before PR 26431; nothing is read.
    from config.batch_pipeline_language import (
        declared_language,
        profile_inherited_language,
        unsupported_declaration_kept,
    )

    monkeypatch.setenv(switch, 'false')
    flag.admit('on')
    user = profile_user('ja')
    assert await unsupported_declaration_kept({}, user, 'on') is False and flag.reads == []
    assert declared_language({}, user) == 'ja' and profile_inherited_language({}, user, True) == 'ja'


@pytest.mark.asyncio
async def test_the_local_override_and_a_failing_store_read(monkeypatch, flag):
    from config import reliability_experiments
    from config.batch_pipeline_language import unsupported_declaration_kept

    monkeypatch.setenv(reliability_experiments.ENV, FLAG)
    assert await unsupported_declaration_kept({}, profile_user('ja'), 'anyone') is True
    monkeypatch.delenv(reliability_experiments.ENV)
    monkeypatch.setattr(reliability_experiments, '_resolver', Mock(side_effect=RuntimeError('store down')))
    # A switch never fails the path it guards: an unreadable rule is main's behaviour.
    assert await unsupported_declaration_kept({}, profile_user('ja'), 'on') is False
    assert await unsupported_declaration_kept({}, profile_user('ja'), None) is False


TARGETS = [{}, {'language': None}, {'language': ''}, {'language': 'en'}, {'language': 'ja'}, {'language': 'multi'}]
TARGETS += [{'language': 'sr'}, {'language': 'hr'}, {'language': ' EN-us '}, {'language': 'xx'}]
USERS = [
    profile_user(language, sessions, single)
    for language in (None, '', 'en', 'ja', 'ko-KR', 'multi', 'sr', 'hr', 'xx')
    for sessions in (MULTILINGUAL, ENGLISH_WITH_NOISE, None)
    for single in (False, True)
]


@pytest.mark.parametrize('inherit', [True, False])
def test_flag_off_is_main_for_every_declaration(inherit):
    # keep_unsupported False is what an account outside the experiment gets: main's two functions, value for value.
    from config.batch_pipeline_language import declared_language, profile_inherited_language

    for target in TARGETS:
        for user in USERS:
            assert declared_language(target, user) == main_declared_language(target, user)
            assert declared_language(target, user, False) == main_declared_language(target, user)
            assert profile_inherited_language(target, user, inherit) == main_inherited_language(target, user, inherit)
            assert profile_inherited_language(target, user, inherit, False) == main_inherited_language(
                target, user, inherit
            )


@pytest.mark.asyncio
@pytest.mark.parametrize('inherit', [True, False])
async def test_flag_on_changes_only_an_unsupported_declaration_and_restores_the_rule_before_the_profile(
    monkeypatch, flag, inherit
):
    # For the uploads it keeps, the declaration is the kept one (declared_unsupported_language), whatever the
    # inheritance switch says; for every other upload it is main's answer with the rule on. With inheritance on
    # that is the language main routes by with the profile rule switched off (the rule before PR 26431).
    from config.batch_pipeline_language import (
        declared_language,
        declared_unsupported_language,
        pin_untrusted,
        profile_inherited_language,
        unsupported_declaration_kept,
    )

    flag.admit('on')
    changed = 0
    for target in TARGETS:
        for user in USERS:
            keep = await unsupported_declaration_kept(target, user, 'on')
            got = (declared_language(target, user, keep), profile_inherited_language(target, user, inherit, keep))
            main = (main_declared_language(target, user), main_inherited_language(target, user, inherit))
            if not keep:
                assert got == main
                continue
            changed += 1
            kept = declared_unsupported_language(target, user)
            assert pin_untrusted(user) and kept
            # One answer from both helpers: a conversation 'multi' or an unknown code never hides the user's
            # declaration, with inheritance on or off.
            assert got == (kept, kept if inherit else None)
            if inherit:
                with monkeypatch.context() as before:
                    before.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'false')
                    assert main_inherited_language(target, user, inherit) == kept
    assert changed


@pytest.mark.parametrize('conversation, user_language, expected', [row for row in DECLARATIONS if row[2]])
def test_a_kept_declaration_is_the_declared_language_whatever_the_conversation_holds(
    conversation, user_language, expected
):
    # What unsupported_declaration_kept decided on is what intake routes by: a conversation language that
    # declares nothing ('multi', 'auto', an unknown code) falls through to the user's, as in inherited_language.
    from config.batch_pipeline_language import declared_language, profile_inherited_language

    target, user = {'language': conversation}, profile_user(user_language)
    assert declared_language(target, user, True) == expected
    assert profile_inherited_language(target, user, True, True) == expected
    assert profile_inherited_language(target, user, False, True) is None
    assert declared_language(target, user) == 'multi'


def test_serving_and_shadow_intake_share_the_helpers():
    from config import batch_pipeline_language
    from utils.batch_pipeline import intake, shadow_intake

    assert intake.unsupported_declaration_kept is batch_pipeline_language.unsupported_declaration_kept
    assert shadow_intake.unsupported_declaration_kept is batch_pipeline_language.unsupported_declaration_kept
    assert intake.declared_language is batch_pipeline_language.declared_language
    assert intake.profile_inherited_language is shadow_intake.profile_inherited_language


def test_the_experiment_is_registered_and_off_by_default(monkeypatch):
    from config import reliability_experiments

    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', None)
    assert reliability_experiments.DECLARED_UNSUPPORTED_LANGUAGE_ROUTE_FLAG_KEY == FLAG
    assert FLAG in reliability_experiments.EXPERIMENTS
    assert reliability_experiments.enabled(FLAG, 'anyone') is False
