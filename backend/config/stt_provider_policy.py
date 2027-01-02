"""Authoritative serving policy for every speech-to-text provider.

This module is deliberately code-owned rather than environment-owned: changing a
provider's serving availability requires one reviewed change here. Deployment
manifests may choose ordering, but cannot reactivate a provider absent from this
policy. Add a provider to selected surfaces below only after its credentials,
traffic contract, and regression coverage are ready.
"""

from __future__ import annotations

import os
from enum import Enum
from typing import Final, Mapping

from config.live_stt_gpu_fleet import gpu_fleet_off, streaming_parakeet_slot_enabled


class STTServingSurface(str, Enum):
    STREAMING = 'streaming'
    PRERECORDED = 'prerecorded'
    PTT = 'ptt'
    HELD_RECOVERY = 'held_recovery'


DEEPGRAM_CLOUD_PROVIDER: Final = 'deepgram_cloud'
DEEPGRAM_SELF_HOSTED_PROVIDER: Final = 'deepgram_self_hosted'
MODULATE_PROVIDER: Final = 'modulate'
PARAKEET_PROVIDER: Final = 'parakeet'
SONIOX_PROVIDER: Final = 'soniox'

DEEPGRAM_PROVIDERS: Final[tuple[str, ...]] = (DEEPGRAM_CLOUD_PROVIDER, DEEPGRAM_SELF_HOSTED_PROVIDER)
DEEPGRAM_MODEL_TOKENS: Final[frozenset[str]] = frozenset({'deepgram', 'nova-2', 'nova-3', 'dg-nova-2', 'dg-nova-3'})

# Velma-2 is the live fallback for every language we can safely send to its
# automatic-detection mode. Keep this capability at the policy boundary rather
# than beside one caller: a user may choose multi-language mode independently
# of their primary language.
MODULATE_SUPPORTED_LANGUAGES: Final[frozenset[str]] = frozenset(
    {
        'multi',
        'en',
        'af',
        'sq',
        'ar',
        'az',
        'eu',
        'be',
        'bn',
        'bs',
        'bg',
        'ca',
        'zh',
        'hr',
        'cs',
        'da',
        'nl',
        'et',
        'fi',
        'fr',
        'gl',
        'de',
        'el',
        'gu',
        'he',
        'hi',
        'hu',
        'id',
        'it',
        'ja',
        'kn',
        'kk',
        'ko',
        'lv',
        'lt',
        'mk',
        'ms',
        'ml',
        'mr',
        'no',
        'fa',
        'pl',
        'pt',
        'pa',
        'ro',
        'ru',
        'sr',
        'sk',
        'sl',
        'es',
        'sw',
        'sv',
        'tl',
        'ta',
        'te',
        'th',
        'tr',
        'uk',
        'ur',
        'vi',
        'cy',
    }
)

# This is the single source of truth for provider enablement. Batch stays on
# Parakeet/Velma. Future availability changes start here.
PROVIDER_SERVING_SURFACES: Final[Mapping[str, frozenset[STTServingSurface]]] = {
    # Deepgram retired 2026-08-27 (no contract); do not route or add keys.
    # Deliberately absent from this map: provider_is_enabled answers False for
    # both DEEPGRAM_PROVIDERS on every surface, so selection can never admit a
    # `dg-*` model, and a deployment that still lists one is warned at startup
    # (utils/stt/streaming.py validate_streaming_stt_env) and skipped here.
    MODULATE_PROVIDER: frozenset(
        {
            STTServingSurface.STREAMING,
            STTServingSurface.PRERECORDED,
            STTServingSurface.PTT,
        }
    ),
    PARAKEET_PROVIDER: frozenset(
        {
            STTServingSurface.STREAMING,
            STTServingSurface.PRERECORDED,
            STTServingSurface.PTT,
        }
    ),
    # Async is admitted for fenced held recovery and, on the prerecorded surface,
    # only through the batch route table: no prerecorded model token maps to Soniox
    # (config.prerecorded_stt.provider_for_model_token) and it is absent from
    # DEFAULT_MODELS_BY_SURFACE, so general prerecorded/PTT selection keeps its
    # existing providers. The table may start a unit on Soniox (a primary) or keep it
    # failover-only, per table; the paid-once bound caps every unit's billable attempts.
    SONIOX_PROVIDER: frozenset(
        {STTServingSurface.STREAMING, STTServingSurface.HELD_RECOVERY, STTServingSurface.PRERECORDED}
    ),
}

# One independent call after a validated Modulate-empty held recovery, inside
# the same paid intent. BATCH_PIPELINE_SECOND_MULTILINGUAL_ENABLED is its kill switch.
HELD_RECOVERY_SECOND_PROVIDER: Final[str | None] = SONIOX_PROVIDER

# Defaults are also policy-owned so a deployment fallback cannot drift from the
# providers approved above. A deployment's literal ordering is checked against
# these values by validate-backend-runtime-env.py.
#
DEFAULT_MODELS_BY_SURFACE: Final[Mapping[STTServingSurface, tuple[str, ...]]] = {
    # Velma-2 leads on cost, and its failures are recoverable: a mid-session
    # error frame hands the stream to Soniox rather than ending it (#12459), which
    # is what the second slot is for. Soniox only ever serves as that failover
    # hop, so judge it by the failover metrics, not by session-start acceptance
    # (#13662). The plain Parakeet last-resort slot is retired independently of
    # the reviewed parakeet-window lane and can be restored by its kill switch.
    STTServingSurface.STREAMING: ('modulate-velma-2', 'soniox'),
    # Batch work is queued, so Parakeet's bounded GPU means waiting rather than the
    # user-visible failure it causes on the streaming surface. Prefer the self-hosted
    # provider here and keep Velma as the overflow.
    STTServingSurface.PRERECORDED: ('parakeet', 'modulate-velma-2'),
    STTServingSurface.PTT: ('modulate-velma-2', 'parakeet'),
}

# The Parakeet deployment has distinct batch and real-time models. The batch
# `parakeet-tdt-0.6b-v3` model can detect 25 languages, while streaming and
# PTT both use the English-only `parakeet-rnnt-1.1b` model. Keep capabilities
# tied to the deployed model rather than to the provider token, so a model
# change must update this policy and its regression coverage together.
PARAKEET_MODEL_BY_SURFACE: Final[Mapping[STTServingSurface, str]] = {
    STTServingSurface.STREAMING: 'nvidia/parakeet-rnnt-1.1b',
    STTServingSurface.PTT: 'nvidia/parakeet-rnnt-1.1b',
    STTServingSurface.PRERECORDED: 'nvidia/parakeet-tdt-0.6b-v3',
}
PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL: Final[Mapping[str, frozenset[str]]] = {
    'nvidia/parakeet-rnnt-1.1b': frozenset({'en'}),
    'nvidia/parakeet-tdt-0.6b-v3': frozenset(
        {
            'multi',
            'bg',
            'hr',
            'cs',
            'da',
            'nl',
            'en',
            'et',
            'fi',
            'fr',
            'de',
            'el',
            'hu',
            'it',
            'lt',
            'lv',
            'mt',
            'pl',
            'pt',
            'ro',
            'ru',
            'sk',
            'sl',
            'es',
            'sv',
            'uk',
        }
    ),
}


# A local or offline dev stack has no RNNT streaming deployment. Its keyless live
# STT service (scripts/dev-harness/dev_harness/local_stt_service.py) serves the
# streaming route with the batch checkpoint and declares that here, so capability
# checks describe the model that actually answers. Every other stage ignores the
# declaration: production's capabilities stay the pinned ones above.
LOCAL_PARAKEET_STREAMING_MODEL_ENV: Final = 'LOCAL_PARAKEET_STREAMING_MODEL'
_LOCAL_DEV_STAGES: Final = frozenset({'local', 'offline'})


# Mirrors CohereServes in backend-go/internal/batch/rules/compute_routes.go. The model answers any other language
# with invented text instead of failing, so nothing else may reach it, an undeclared language included.
COHERE_BATCH_LANGUAGES: Final[frozenset[str]] = frozenset({'ja', 'ko', 'zh', 'ar', 'vi'})


def cohere_batch_serves(language: str | None) -> bool:
    """Whether the Cohere batch lane may transcribe a declared language."""
    tags = (language or '').lower().replace('_', '-').split('-')
    # Hong Kong and Macau Chinese is usually spoken Cantonese.
    return tags[0] in COHERE_BATCH_LANGUAGES and not (tags[0] == 'zh' and {'hk', 'mo'} & set(tags[1:]))


def parakeet_model_for_surface(surface: STTServingSurface) -> str:
    """Return the Parakeet model that serves a surface on this deployment."""
    if surface == STTServingSurface.STREAMING and os.getenv('OMI_ENV_STAGE', '').strip().lower() in _LOCAL_DEV_STAGES:
        declared = os.getenv(LOCAL_PARAKEET_STREAMING_MODEL_ENV, '').strip()
        if declared in PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL:
            return declared
    return PARAKEET_MODEL_BY_SURFACE[surface]


def parakeet_supports_language(surface: STTServingSurface, language: str) -> bool:
    """Return whether the deployed Parakeet model supports a normalized language."""
    model = parakeet_model_for_surface(surface)
    return language.strip().lower() in PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL[model]


def normalized_stt_language(language: str | None) -> str:
    """Return the base language code accepted by provider capability maps."""
    if not language:
        return ''
    return language.split('-')[0].split('_')[0].lower()


# Profile equivalence is not provider capability or a change to the recorded
# language. Only near-identical spoken pairs belong in this small map.
LANGUAGE_EQUIVALENCE: Final[Mapping[str, str]] = {'ur': 'hi', 'hr': 'sr', 'bs': 'sr', 'id': 'ms'}


def canonical_language(language: str | None) -> str:
    code = normalized_stt_language(language)
    return LANGUAGE_EQUIVALENCE.get(code, code)


# Soniox rejects any ``language_hints`` entry outside this vocabulary with
# ``400 invalid_request Invalid language hint`` at the config frame, killing the
# socket after the WebSocket upgrade already succeeded (prod backend-listen,
# Loop S sensor 2026-09-02/03: ~16/24h, one window every 30 minutes for 6+ h).
# Source: https://soniox.com/docs/stt/concepts/supported-languages (single
# unified model; the page's per-model authority is the authenticated Get-models
# endpoint, which lists the same languages). Kept beside the other capability
# tables so a provider vocabulary change is one reviewed change here. Note the
# 'multi' sentinel is deliberately absent: it is ours, not an ISO code, and
# auto-detect sessions must send no hint at all.
SONIOX_SUPPORTED_LANGUAGE_HINTS: Final[frozenset[str]] = frozenset(
    {
        'af',
        'sq',
        'ar',
        'az',
        'eu',
        'be',
        'bn',
        'bs',
        'bg',
        'ca',
        'zh',
        'hr',
        'cs',
        'da',
        'nl',
        'en',
        'et',
        'fi',
        'fr',
        'gl',
        'de',
        'el',
        'gu',
        'he',
        'hi',
        'hu',
        'id',
        'it',
        'ja',
        'kn',
        'kk',
        'ko',
        'lv',
        'lt',
        'mk',
        'ms',
        'ml',
        'mr',
        'no',
        'fa',
        'pl',
        'pt',
        'pa',
        'ro',
        'ru',
        'sr',
        'sk',
        'sl',
        'es',
        'sw',
        'sv',
        'tl',
        'ta',
        'te',
        'th',
        'tr',
        'uk',
        'ur',
        'vi',
        'cy',
    }
)


def soniox_accepts_language_hint(language: str | None) -> bool:
    """Return whether Soniox's documented vocabulary accepts this base code as a hint.

    Selection treats Soniox as serviceable for every language because the model
    identifies the language itself; this gate governs only the *hint* field, the
    one part of the config frame the provider validates against a closed set.
    """
    return normalized_stt_language(language) in SONIOX_SUPPORTED_LANGUAGE_HINTS


# Velma-2 batch accepts an optional ISO 639-1 ``language`` hint
# (docs.modulate.ai/api/velma_2_stt_batch.yaml) and rejects invalid codes with
# HTTP 400. Restrict hints to verified Modulate codes that batch Parakeet
# cannot serve (checked via ``parakeet_supports_language(PRERECORDED, code)``
# rather than maintaining a second frozenset): Parakeet-served declarations
# (such as an app-language ``en``/``pt``/``es`` pin or a fleet-off fallback)
# stay on Velma auto-detect across batch, recovery, redrive, and fast-finish.
MODULATE_LANGUAGE_HINT_ALIASES: Final[Mapping[str, str]] = {
    'iw': 'he',  # Legacy ISO 639-1 Hebrew (Android Locale)
    'in': 'id',  # Legacy ISO 639-1 Indonesian
    'fil': 'tl',  # ISO 639-2 Filipino -> ISO 639-1 Tagalog
    'nb': 'no',  # Norwegian Bokmal -> Norwegian
    'nn': 'no',  # Norwegian Nynorsk -> Norwegian
}


def modulate_language_code(language: str | None) -> str | None:
    """Map an Omi language code/locale to the ISO 639-1 code Velma-2 accepts, or None when it accepts none."""
    if not isinstance(language, str):
        return None
    code = normalized_stt_language(language.strip())
    mapped = MODULATE_LANGUAGE_HINT_ALIASES.get(code, code)
    return mapped if mapped != 'multi' and mapped in MODULATE_SUPPORTED_LANGUAGES else None


def modulate_language_hint(language: str | None) -> str | None:
    """Map an Omi language code/locale to Velma-2's ISO 639-1 hint, or None for auto-detect."""
    code = modulate_language_code(language)
    return None if code is None or parakeet_supports_language(STTServingSurface.PRERECORDED, code) else code


def reported_language(language: object) -> str:
    """A language code as a vendor reported it, in the codes ``modulate_language_hint`` uses; '' when it named none."""
    code = normalized_stt_language(language.strip()) if isinstance(language, str) else ''
    return '' if code in {'multi', 'auto', 'und', 'unknown'} else MODULATE_LANGUAGE_HINT_ALIASES.get(code, code)


def modulate_supports_language(language: str | None) -> bool:
    """Return whether Velma-2 accepts a language code on a serving surface."""
    return normalized_stt_language(language) in MODULATE_SUPPORTED_LANGUAGES


def supports_live_multilingual_mode(language: str | None) -> bool:
    """Return whether a live user language can enter Modulate auto-detection."""
    return modulate_supports_language(language)


def provider_for_model_token(model: str) -> str | None:
    """Return the provider owning a known model token.

    A Deepgram token names the model, not the deployment serving it. Report the
    hosted identity; use ``deepgram_provider_for_runtime`` where it matters.
    """
    normalized = model.strip().lower()
    if normalized in ('parakeet', 'parakeet-window'):
        return PARAKEET_PROVIDER
    if normalized == 'modulate-velma-2':
        return MODULATE_PROVIDER
    if normalized == 'soniox':
        return SONIOX_PROVIDER
    if normalized in DEEPGRAM_MODEL_TOKENS:
        return DEEPGRAM_CLOUD_PROVIDER
    return None


def deepgram_provider_for_runtime(self_hosted: bool) -> str:
    """Return which Deepgram provider a runtime is actually serving from."""
    return DEEPGRAM_SELF_HOSTED_PROVIDER if self_hosted else DEEPGRAM_CLOUD_PROVIDER


def provider_is_enabled(provider: str, surface: STTServingSurface) -> bool:
    """Return whether a provider may serve the specified product surface."""
    # Modulate is a vendor, not a fleet GPU: it keeps live streaming after the shared fleet retires.
    if gpu_fleet_off() and provider == PARAKEET_PROVIDER:
        return False
    return surface in PROVIDER_SERVING_SURFACES.get(provider, frozenset())


def deepgram_cloud_serves_streaming() -> bool:
    """Whether a customer's own Deepgram key can pay for live streaming STT.

    Billing exempts a BYOK Deepgram session from the managed allowance only
    while Deepgram Cloud may serve streaming; otherwise Omi-funded providers do.
    """
    return provider_is_enabled(DEEPGRAM_CLOUD_PROVIDER, STTServingSurface.STREAMING)


def model_is_enabled(model: str, surface: STTServingSurface) -> bool:
    """Return whether a model token may serve a surface.

    A Deepgram token is admissible when either deployment is allowed. Selection
    re-checks the runtime's own provider, so this cannot reach a withheld one.
    """
    if (
        model.strip().lower() == 'parakeet'
        and surface == STTServingSurface.STREAMING
        and not streaming_parakeet_slot_enabled()
    ):
        return False
    if model.strip().lower() == 'parakeet-window' and surface != STTServingSurface.STREAMING:
        return False
    provider = provider_for_model_token(model)
    if provider is None:
        return False
    if provider in DEEPGRAM_PROVIDERS:
        return any(provider_is_enabled(candidate, surface) for candidate in DEEPGRAM_PROVIDERS)
    return provider_is_enabled(provider, surface)


def default_models_for_surface(surface: STTServingSurface) -> tuple[str, ...]:
    """Return the canonical model ordering for one serving surface."""
    models = DEFAULT_MODELS_BY_SURFACE[surface]
    if surface == STTServingSurface.STREAMING and streaming_parakeet_slot_enabled():
        models += ('parakeet',)
    return tuple(model for model in models if model_is_enabled(model, surface))


def canonical_model_config(surface: STTServingSurface) -> str:
    """Return the deployment-safe comma-separated model preference."""
    return ','.join(default_models_for_surface(surface))


def provider_for_service(service: object) -> str | None:
    """Return the provider token a serving ``STTService`` belongs to.

    The inverse of ``provider_for_model_token`` for callers holding a resolved
    service rather than a configured model string, so a mid-session failover can
    exclude the provider that just died.
    """
    value = getattr(service, 'value', service)
    if value == 'modulate':
        return MODULATE_PROVIDER
    if value == 'soniox':
        return SONIOX_PROVIDER
    if value == 'parakeet':
        return PARAKEET_PROVIDER
    if value == 'deepgram':
        return DEEPGRAM_CLOUD_PROVIDER
    return None
