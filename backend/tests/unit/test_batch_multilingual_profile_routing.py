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
def test_profile_inherited_language_is_the_one_rule_for_serving_intake(monkeypatch, switch, inherit, expected):
    from config.batch_pipeline_language import profile_inherited_language
    from utils.batch_pipeline import intake

    if switch is not None:
        monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', switch)
    assert profile_inherited_language({'language': 'en'}, multi_user(MULTILINGUAL), inherit) == expected
    # Intake calls this helper rather than their own copy.
    assert intake.profile_inherited_language is profile_inherited_language


# --- An unsupported declaration is kept ------------------------------------------------------------------------
#
# The rule above exists because a supported pin is usually the app language. A declared Japanese is not a
# claim that Parakeet can transcribe the audio, so dropping it only sends the upload to the GPU to be refused.


def profile_user(language, sessions=MULTILINGUAL, single=False):
    return {
        'language': language,
        'transcription_preferences': {'single_language_mode': single},
        PROFILE_FIELD: sessions,
    }


def main_declared_language(target, user):
    """``_declared_language`` as PR 26431 wrote it: the reference for every other upload."""
    from config.batch_pipeline_language import pin_untrusted
    from config.stt_provider_policy import normalized_stt_language

    if pin_untrusted(user):
        return 'multi'
    return normalized_stt_language(target.get('language') or user.get('language'))


def main_inherited_language(target, user, inherit):
    """``profile_inherited_language`` as PR 26431 wrote it: the reference for every other upload."""
    from config.batch_language_recovery import inherited_language
    from config.batch_pipeline_language import pin_untrusted

    if not inherit or pin_untrusted(user):
        return None
    return inherited_language(target.get('language'), user.get('language'))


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


@pytest.mark.parametrize(
    'switch', ['BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED']
)
def test_either_kill_switch_of_the_profile_rule_trusts_the_declaration(monkeypatch, switch):
    # With the profile rule off the declaration is trusted for everyone, as before PR 26431.
    from config.batch_pipeline_language import declared_language, profile_inherited_language

    monkeypatch.setenv(switch, 'false')
    user = profile_user('ja')
    assert declared_language({}, user) == 'ja' and profile_inherited_language({}, user, True) == 'ja'


TARGETS = [{}, {'language': None}, {'language': ''}, {'language': 'en'}, {'language': 'ja'}, {'language': 'multi'}]
TARGETS += [{'language': 'sr'}, {'language': 'hr'}, {'language': ' EN-us '}, {'language': 'xx'}]
USERS = [
    profile_user(language, sessions, single)
    for language in (None, '', 'en', 'ja', 'ko-KR', 'multi', 'sr', 'hr', 'xx')
    for sessions in (MULTILINGUAL, ENGLISH_WITH_NOISE, None)
    for single in (False, True)
]


@pytest.mark.parametrize('inherit', [True, False])
def test_only_an_unsupported_declaration_of_a_profile_user_is_kept(monkeypatch, inherit):
    # Where a profile user declares a language Parakeet cannot serve, both helpers answer with it, whatever the
    # inheritance switch says; every other upload gets PR 26431's answer. With inheritance on, the kept language
    # is the one the profile rule's own kill switch routes by.
    from config.batch_pipeline_language import (
        declared_language,
        declared_unsupported_language,
        pin_untrusted,
        profile_inherited_language,
    )

    changed = 0
    for target in TARGETS:
        for user in USERS:
            got = (declared_language(target, user), profile_inherited_language(target, user, inherit))
            kept = declared_unsupported_language(target, user) if pin_untrusted(user) else None
            if not kept:
                assert got == (main_declared_language(target, user), main_inherited_language(target, user, inherit))
                continue
            changed += 1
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
    # A conversation language that declares nothing ('multi', 'auto', an unknown code) falls through to the
    # user's, as in inherited_language.
    from config.batch_pipeline_language import declared_language, profile_inherited_language

    target, user = {'language': conversation}, profile_user(user_language)
    assert declared_language(target, user) == expected
    assert profile_inherited_language(target, user, True) == expected
    assert profile_inherited_language(target, user, False) is None


def test_serving_intake_shares_the_helpers():
    from config import batch_pipeline_language
    from utils.batch_pipeline import intake

    assert intake.declared_language is batch_pipeline_language.declared_language
    assert intake.profile_inherited_language is batch_pipeline_language.profile_inherited_language
