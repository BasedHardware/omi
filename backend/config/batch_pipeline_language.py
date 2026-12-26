"""Language eligibility before new sync batch custody; independent of legacy mode."""

import os

from config import reliability_experiments
from config.batch_language_recovery import inherited_language
from config.prerecorded_language import language_class
from config.refactor_switches import default_on
from config.stt_provider_policy import (
    MODULATE_SUPPORTED_LANGUAGES,
    PARAKEET_MODEL_BY_SURFACE,
    PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL,
    STTServingSurface,
    normalized_stt_language,
)


def admission_language_exclusion_enabled() -> bool:
    """Ship-on; explicit false restores the former admission and LID inputs."""
    return default_on(
        'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED',
        os.getenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'true').strip().lower() != 'false',
    )


def admission_language_sample_enabled() -> bool:
    """Ship-on; an unknown-multilingual upload is admitted only after its first unit's LID is Parakeet-safe.

    Explicit false restores the full exclusion (every such upload stays on legacy).
    """
    return default_on(
        'BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED',
        os.getenv('BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED', 'true').strip().lower() != 'false',
    )


def guarded_unit_provider_enabled() -> bool:
    """Route sync units the worker would language-block through provider STT."""
    return os.getenv('BATCH_ADMISSION_GUARDED_UNIT_PROVIDER_ENABLED', 'false').strip().lower() == 'true'


def multilingual_profile_routing_enabled() -> bool:
    """Ship-on kill switch; false trusts a supported conversation pin for every multi-language user again."""
    return default_on(
        'BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED',
        os.getenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'true').strip().lower() != 'false',
    )


def language_decision_reuse_enabled() -> bool:
    """Ship-on kill switch; false probes every unit again and neither reads nor writes conversation decisions."""
    return default_on(
        'BATCH_LANGUAGE_DECISION_REUSE_ENABLED',
        os.getenv('BATCH_LANGUAGE_DECISION_REUSE_ENABLED', 'true').strip().lower() != 'false',
    )


# A live session counts as unsupported speech when at least this many of its classified transcript
# segments, and this share of them, are in languages batch Parakeet cannot transcribe. The projection counts
# segments (utils/stt/language_policy.py increments once per classified segment), not words. A stray
# segment or two (one 'vi' in 172 'en') is classifier noise, not a speaker of that language.
PROFILE_MIN_UNSUPPORTED_SEGMENTS = 10
PROFILE_MIN_UNSUPPORTED_SHARE = 0.2
# Sessions out of the rolling projection (database/live_language_profile.py keeps the last 20).
PROFILE_MIN_SESSIONS = 2
PROFILE_FIELD = 'live_stt_language_sessions_v2'
# The admission reason for this rule: intake samples it like unknown_multilingual_conversation, and the record
# lane gives it to legacy multilingual STT like any exclusion. Distinct so logs and readbacks can attribute it.
MULTILINGUAL_PROFILE = 'multilingual_profile'


def _parakeet_batch_languages() -> frozenset[str]:
    return PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL[PARAKEET_MODEL_BY_SURFACE[STTServingSurface.PRERECORDED]] - {'multi'}


def _profile_class(code: str) -> str:
    """'unsupported', 'unknown' or 'supported' for one profile code, by the codebase's own ``language_class``.

    Unknown codes ('und') are not evidence. Live profiles store canonical codes, and a canonical code can stand
    for languages on both sides ('sr' is Serbian, Croatian or Bosnian; only Croatian is Parakeet's). Such a code
    counts as unsupported: the cost is a sampled check for a Croatian speaker, never Serbian sent to Parakeet.
    """
    cls = language_class(code)
    return cls if cls in ('unsupported', 'unknown') else 'supported'


def profile_speaks_unsupported(user: dict) -> bool:
    """Whether the user's own recent live speech shows a language batch Parakeet cannot transcribe.

    Reads only the user document the caller already loaded (no I/O). Malformed rows count as nothing.
    """
    sessions = user.get(PROFILE_FIELD)
    if not isinstance(sessions, list):
        return False
    hits = 0
    for counts in sessions:
        if not isinstance(counts, dict):
            continue
        valid = {code: n for code, n in counts.items() if isinstance(code, str) and type(n) is int and n > 0}
        # Unknown codes ('und') are not evidence either way: they count in neither the numerator nor the share.
        classes = {code: _profile_class(normalized_stt_language(code)) for code in valid}
        total = sum(n for code, n in valid.items() if classes[code] != 'unknown')
        other = sum(n for code, n in valid.items() if classes[code] == 'unsupported')
        if other >= PROFILE_MIN_UNSUPPORTED_SEGMENTS and other >= PROFILE_MIN_UNSUPPORTED_SHARE * total:
            hits += 1
    return hits >= PROFILE_MIN_SESSIONS


def pin_untrusted(user: dict) -> bool:
    """A multi-language user whose live speech shows a language Parakeet cannot transcribe (switch on).

    For such a user a supported conversation pin is usually the app language, not evidence. Either kill switch
    (this rule's, or the admission exclusion's) restores the former admission and input selection."""
    single = (user.get('transcription_preferences') or {}).get('single_language_mode')
    return (
        not single
        and admission_language_exclusion_enabled()
        and multilingual_profile_routing_enabled()
        and profile_speaks_unsupported(user)
    )


def declared_unsupported_language(target: dict, user: dict) -> str | None:
    """The conversation-or-user declaration when it names a known language batch Parakeet cannot serve, else None.

    The declaration is ``inherited_language`` (conversation first, then the user; 'multi', unknown strings and
    blanks declare nothing), and "cannot serve" is the same test as ``batch_admission_language``'s
    ``known_unsupported_language``. Pure: reads only the two documents the caller already loaded."""
    code = inherited_language(target.get('language'), user.get('language'))
    return code if code and code not in _parakeet_batch_languages() else None


async def unsupported_declaration_kept(target: dict, user: dict, uid: str | None) -> bool:
    """Experiment declared_unsupported_language_route, decided once per upload for serving and shadow intake.

    True only for a multilingual-profile user (``pin_untrusted``) whose declaration is a known language Parakeet
    cannot serve, on an admitted account. The rule that distrusts a pin exists because a supported pin is usually
    the app language; a declared Japanese is not a claim that Parakeet can transcribe the audio, so dropping it
    only sends the upload to the GPU to be refused there. The experiment is read for these uploads alone, from
    the process's rule snapshot (no customer-database read); every other upload never reaches the read."""
    if not pin_untrusted(user) or declared_unsupported_language(target, user) is None:
        return False
    await reliability_experiments.warm(uid)
    return reliability_experiments.enabled(reliability_experiments.DECLARED_UNSUPPORTED_LANGUAGE_ROUTE_FLAG_KEY, uid)


def declared_language(target: dict, user: dict, keep_unsupported: bool = False) -> str:
    """The conversation-or-user declaration; 'multi' for a multilingual-profile user, whose pin is not evidence.

    ``keep_unsupported`` (``unsupported_declaration_kept``) restores the declaration for such a user: the one
    that helper decided on (``declared_unsupported_language``), so a conversation language that declares nothing
    ('multi', 'auto', an unknown code) cannot hide the user's, also with language inheritance switched off."""
    if pin_untrusted(user):
        kept = declared_unsupported_language(target, user) if keep_unsupported else None
        return kept or 'multi'
    return normalized_stt_language(target.get('language') or user.get('language'))


def go_session_language(target: dict, user: dict) -> str:
    """The language an upload carries into Go Batch, whose GPU worker runs no language check of its own.

    Go trusts this value: a language Parakeet supports is transcribed on the GPU as declared, and 'multi' is
    refused by the worker and handed to a vendor. So a supported pin of a multilingual-profile user becomes
    'multi'. Every other declaration passes through unchanged, including one Parakeet cannot serve, which
    already starts on a vendor. Pure: reads only the two documents the caller already loaded."""
    language = target.get('language') or user.get('language') or 'multi'
    return 'multi' if language_class(language) == 'supported' and pin_untrusted(user) else language


def profile_inherited_language(target: dict, user: dict, inherit: bool, keep_unsupported: bool = False) -> str | None:
    """``inherited_language`` when inheritance is on, except a multilingual-profile user's pin is never inherited.

    Serving intake and shadow intake both use this, so the two stages stay in step. It covers every legacy mode
    and an existing ``batch_sync_v1`` owner, which skips admission: such units are classified per unit as
    ``multi``. ``keep_unsupported`` (``unsupported_declaration_kept``) inherits the declaration again, which is
    then by definition a known language Parakeet cannot serve."""
    if not inherit or (pin_untrusted(user) and not keep_unsupported):
        return None
    return inherited_language(target.get('language'), user.get('language'))


def batch_admission_language(user: dict, conversation: dict) -> tuple[str | None, str | None]:
    """Return the declared language or a bounded exclusion reason.

    A non-single-language preference requires a supported bound conversation.
    Recognized conversation context outranks the user's preference, matching
    language inheritance. Unknown strings never establish model capability.

    For a multi-language user whose own live speech shows a language Parakeet cannot
    transcribe, a supported conversation pin is not evidence either: it is usually the
    app language, stamped on every conversation. Such uploads return ``multilingual_profile``:
    sync intake classifies them on audio (the sampled LID path) and the record lane gives a new
    owner to legacy multilingual STT, instead of either going straight to Parakeet.
    """
    parakeet = _parakeet_batch_languages()

    def code(value):
        return normalized_stt_language(value.strip()) if isinstance(value, str) else ''

    conversation_language = code(conversation.get('language'))
    user_language = code(user.get('language'))
    known = (MODULATE_SUPPORTED_LANGUAGES | parakeet) - {'multi'}
    effective = next((value for value in (conversation_language, user_language) if value in known), '')
    if effective and effective not in parakeet:
        return None, 'known_unsupported_language'
    single = (user.get('transcription_preferences') or {}).get('single_language_mode')
    if not single or user_language not in known:
        if conversation_language not in parakeet:
            return None, 'unknown_multilingual_conversation'
        if pin_untrusted(user):
            return None, MULTILINGUAL_PROFILE
        return conversation_language, None
    return effective or user_language, None
