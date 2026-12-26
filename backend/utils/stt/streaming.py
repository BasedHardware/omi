"""Live STT provider sockets: fallback connection chains, per-language/surface
provider selection, and the process-local health circuit.

The chain must advance to the next configured provider when a primary cannot
open a socket -- one dead provider otherwise took entire deployments' live
transcription down (#11695, #11752). The full incident narratives and routing
rationale live in backend/utils/stt/ARCHITECTURE.md so this file stays under
the product-file line ratchet.
"""

from utils.stt_cap_dispatch import live_provider
import asyncio
import inspect
import os
import re
import threading
import time
import urllib.parse
from typing import Any, Awaitable, Callable, Dict, Final, List, Optional, Tuple

import websockets
from deepgram import DeepgramClient, DeepgramClientOptions, LiveTranscriptionEvents
from deepgram.clients.live.v1 import LiveOptions

from config.stt_provider_policy import (
    DEEPGRAM_PROVIDERS,
    MODULATE_PROVIDER,
    SONIOX_PROVIDER,
    STTServingSurface,
    deepgram_provider_for_runtime,
    default_models_for_surface,
    modulate_supports_language,
    normalized_stt_language,
    parakeet_supports_language,
    provider_for_model_token,
    provider_is_enabled,
    model_is_enabled,
    supports_live_multilingual_mode,
)
from config.policy.listen import service_models, account_circuit_cooldown
from utils.stt.live_rollout import (
    configured_chain_enabled,
    window_allocation,
    window_language_supported,
)
from config.live_stt_gpu_fleet import parakeet_window_endpoint
from utils.stt.live_health import health
from utils.stt.language_policy import LiveLanguageProfile, prefer_hintable_soniox
from utils.byok import get_byok_key
from utils.executors import sync_executor, run_blocking
from utils.http_client import (  # noqa: F401 — re-exported for streaming_parakeet facade seams
    get_stt_client as get_stt_client,
    get_stt_semaphore as get_stt_semaphore,
)
from utils.log_sanitizer import sanitize_provider_error
from utils.stt.committed_words import remember_provider_word
from utils.stt.provider_stream_end import (  # noqa: F401 — re-exported for live_target_connect & facade callers
    log_connect_rejection as log_connect_rejection,
    observe_connect_seconds as observe_connect_seconds,
)
from utils.stt.modulate_terms import (  # noqa: F401 — re-exported for facade callers
    send_modulate_config as send_modulate_config,
)
from utils.stt.speaker_clustering import (  # noqa: F401 — re-exported for facade callers
    select_speaker_cluster as select_speaker_cluster,
)
from utils.stt.safe_socket import (
    SafeDeepgramSocket as SafeDeepgramSocket,
)  # noqa: F401 — re-exported for backward compat
from config import live_stt_state
from config.live_stt_registry import DEFAULT_IDS, Target
from config.live_stt_recovery import recovery_enabled
from utils.stt.recovery_state import current_recovery
from utils.stt.socket import STTSocket
from utils.stt.replay_delivery import abort_replay_socket
from utils.observability.demand_cohort import MeteredSyncTransport, create_wire_meter
from utils.stt.soniox import SafeSonioxSocket as SafeSonioxSocket, process_audio_soniox as process_audio_soniox  # fmt: skip  # noqa: F401 — re-exported for backward compat
from utils.stt.live_router import target_circuit
from utils.stt.provider_resilience import (
    EXPECTED_REJECTIONS,
    ProviderCircuitBreaker,
    close_rejected_socket,
    fallback_socket_is_serving,
    soniox_circuit_from_env,
)
from utils.stt.speaker_embedding import (  # noqa: F401 — re-exported for streaming_parakeet facade seams
    async_extract_embedding_from_bytes as async_extract_embedding_from_bytes,
    compare_embeddings as compare_embeddings,
)
from utils.observability.fallback import capacity_fallback_kwargs, record_fallback
from utils.stt.stream_close import (
    ACCOUNT_REJECTION_REASONS,
    PROVIDER_AUTH_REJECTED,
    PROVIDER_BUDGET_EXHAUSTED,
    PROVIDER_RATE_LIMITED,
    initialize_stt_stream_close_children,
    record_stt_stream_close,
)
from utils.stt.connect_metrics import (
    CONNECT_FAILURE,
    CONNECT_SUCCESS,
    initialize_stt_provider_connect_children,
    record_stt_provider_connect,
)
from utils.stt.streaming_types import (  # noqa: F401 — re-exported for backward compat
    TERMINAL_REJECTION_STATUSES as TERMINAL_REJECTION_STATUSES,
    DeepgramConnectionRejection as DeepgramConnectionRejection,
    ParakeetConnectionError as ParakeetConnectionError,
    STTService as STTService,
    deepgram_nova3_languages as deepgram_nova3_languages,
    deepgram_nova3_multi_languages as deepgram_nova3_multi_languages,
    deepgram_rejection_status as deepgram_rejection_status,
    make_stream_callback as make_stream_callback,
    should_preserve_filler_words as should_preserve_filler_words,
    sort_segments_by_start as sort_segments_by_start,
    sort_transcript_segments_in_place as sort_transcript_segments_in_place,
)
from utils.stt.streaming_modulate import (  # noqa: F401 — re-exported for backward compat
    MODULATE_DEATH_SERVE_ERROR as MODULATE_DEATH_SERVE_ERROR,
    ModulateConnectionRejection as ModulateConnectionRejection,
    SafeModulateSocket as SafeModulateSocket,
    build_wav_header as build_wav_header,
    modulate_connect_rejection_reason as modulate_connect_rejection_reason,
    modulate_death_reason as modulate_death_reason,
    process_audio_modulate as process_audio_modulate,
    typed_modulate_connect_failure as typed_modulate_connect_failure,
)
from utils.stt.streaming_parakeet import (  # noqa: F401 — re-exported for backward compat
    PARAKEET_WINDOW_SECONDS as PARAKEET_WINDOW_SECONDS,
    PARAKEET_WS_CONNECT_TIMEOUT as PARAKEET_WS_CONNECT_TIMEOUT,
    PARAKEET_WS_DRAIN_TIMEOUT as PARAKEET_WS_DRAIN_TIMEOUT,
    ParakeetStreamingSocket as ParakeetStreamingSocket,
    ParakeetWebSocketSocket as ParakeetWebSocketSocket,
    pcm16_to_wav_bytes as pcm16_to_wav_bytes,
    process_audio_parakeet as process_audio_parakeet,
)

# Private-name compatibility aliases referenced by existing callers/tests.
_TERMINAL_REJECTION_STATUSES = TERMINAL_REJECTION_STATUSES
_build_wav_header = build_wav_header
_pcm16_to_wav_bytes = pcm16_to_wav_bytes
from utils.other.backoff import calculate_backoff_with_jitter
import logging

logger = logging.getLogger(__name__)


_parakeet_circuit = ProviderCircuitBreaker(
    failure_threshold=int(os.getenv('PARAKEET_CIRCUIT_FAILURE_THRESHOLD', '3')),
    cooldown_seconds=float(os.getenv('PARAKEET_CIRCUIT_COOLDOWN_SECONDS', '30')),
    provider_label='parakeet',
)

_deepgram_circuit = ProviderCircuitBreaker(
    failure_threshold=int(os.getenv('DEEPGRAM_CIRCUIT_FAILURE_THRESHOLD', '3')),
    cooldown_seconds=float(os.getenv('DEEPGRAM_CIRCUIT_COOLDOWN_SECONDS', '30')),
    provider_label='deepgram',
)


_modulate_circuit = ProviderCircuitBreaker(
    failure_threshold=int(os.getenv('MODULATE_CIRCUIT_FAILURE_THRESHOLD', '3')),
    cooldown_seconds=float(os.getenv('MODULATE_CIRCUIT_COOLDOWN_SECONDS', '30')),
    serve_error_cooldown_seconds=float(os.getenv('MODULATE_SERVE_ERROR_CIRCUIT_COOLDOWN_SECONDS', '180')),
    serve_error_successes_to_close=int(os.getenv('MODULATE_SERVE_ERROR_SUCCESSES_TO_CLOSE', '3')),
    provider_label='modulate',
)
_soniox_circuit = soniox_circuit_from_env()

# Per-family selection identity (stage + that family's endpoint fingerprint)
# each family breaker was built under; the credential is synced separately as
# account identity. A replaced endpoint or stage change resets only that
# family's selection benches, mirroring FleetHealth._check_identity and
# live_router's identity-keyed _target_circuits; registry targets keep their
# own circuits. One family's input change must not clear a sibling's evidence.
_family_circuits_identity: dict[str, str] = {}
_family_circuits_lock = threading.Lock()

# Zero baselines make provider failures and dead emitters queryable from process start.
initialize_stt_provider_connect_children()
initialize_stt_stream_close_children()


def parakeet_family_circuit_state() -> str:
    return _parakeet_circuit.state


def _circuit_for_primary(primary_service: STTService) -> ProviderCircuitBreaker:
    global _family_circuits_identity
    circuit = None
    if primary_service == STTService.parakeet:
        circuit = _parakeet_circuit
    elif primary_service == STTService.deepgram:
        circuit = _deepgram_circuit
    elif primary_service == STTService.modulate:
        circuit = _modulate_circuit
    elif primary_service == STTService.soniox:
        circuit = _soniox_circuit
    else:
        raise ValueError(f'connection fallback is not defined for a {primary_service.value} primary')
    family = primary_service.value
    selection = live_stt_state.circuit_prefix(family)
    account = live_stt_state.fleet_prefix(family, account=True)
    with _family_circuits_lock:
        seen = _family_circuits_identity.get(family)
        if seen is None:
            _family_circuits_identity[family] = selection
        elif seen != selection:
            # A family's endpoint/stage replacement clears selection evidence,
            # matching FleetHealth._check_identity. Credential rotation clears
            # only account state in sync_account_identity; siblings and registry
            # targets keep their own evidence (live_router._target_circuits).
            circuit.reset_selection()
            _family_circuits_identity[family] = selection
        circuit.sync_account_identity(account)
    return circuit


def open_provider_selection_circuit(provider: str | None, *, reason: str, endpoint: str | None = None) -> bool:
    """Open a provider's process-local selection circuit after a serve-time death.

    Selection normally learns from connect-time outcomes alone, so a provider
    that accepts the upgrade and dies while serving audio is invisible to it:
    the next reconnect's successful connect resets the failure counter. The
    live-session terminal path calls this so reconnecting clients skip the
    provider that just died for one cooldown window. Returns whether a known
    provider's circuit was opened; unknown provider names are tolerated
    (same shapes metrics accept) and simply report ``False``.

    ``endpoint`` carries the selected target's serving endpoint when the
    caller knows it, so a custom-endpoint death benches that endpoint's
    selection state instead of poisoning the family default.
    """
    if not provider:
        return False
    try:
        service = STTService(provider)
    except ValueError:
        return False
    circuit = _circuit_for_primary(service)
    if configured_chain_enabled() and reason in ACCOUNT_REJECTION_REASONS:
        circuit.record_account_failure(account_circuit_cooldown(), error_class=reason)
    else:
        if endpoint is not None and endpoint != live_stt_state.family_endpoint(service.value):
            circuit = target_circuit(
                Target(DEFAULT_IDS.get(service.value, service.value), service.value, 0, endpoint=endpoint),
                circuit,
            )
        circuit.record_serve_failure(error_class=reason)
    health.quarantine(
        service.value,
        'account' if reason in ACCOUNT_REJECTION_REASONS else 'selection',
        (
            circuit.account_cooldown_seconds_remaining
            if reason in ACCOUNT_REJECTION_REASONS
            else circuit.serve_error_bench_seconds
        ),
        endpoint=endpoint,
    )
    # Logged AFTER the record so bench_seconds is the window just armed — an
    # outage keeps dying here from every rescue, and this is what makes the
    # escalation ladder visible in logs instead of a flat repeating record.
    logger.warning(
        'Opening %s selection circuit after serve-time death reason=%s bench_seconds=%s',
        provider,
        reason,
        circuit.serve_error_bench_seconds,
    )
    return True


def _primary_streaming_service() -> Optional[STTService]:
    """First configured provider; see ARCHITECTURE.md (incident history)."""
    for model in (m.strip() for m in service_models(stt_service_models)):
        provider = provider_for_model_token(model)
        if provider is None:
            continue
        if provider in DEEPGRAM_PROVIDERS:
            return STTService.deepgram
        if provider == MODULATE_PROVIDER:
            return STTService.modulate
        if provider == STTService.parakeet.value:
            return STTService.parakeet
        if provider == SONIOX_PROVIDER:
            return STTService.soniox
    return None


def is_stt_available() -> bool:
    """Read-only preflight; see ARCHITECTURE.md (incident history)."""
    if configured_chain_enabled():
        return True  # the chain owns admission, including its bounded last-resort probe
    primary = _primary_streaming_service()
    if primary is None:
        return True
    return _circuit_for_primary(primary).cooldown_elapsed()


def _fallback_failure_reason(error: BaseException) -> str:
    """Classify why a fallback provider could not serve, for the next leg's telemetry."""
    if isinstance(error, ModulateConnectionRejection):
        return error.reason
    if getattr(error, 'reason', None) == 'provider_rate_limited':
        return 'provider_429'
    if isinstance(error, (asyncio.TimeoutError, TimeoutError)):
        return 'timeout'
    detail = str(error).lower()
    if 'limit' in detail or 'quota' in detail or 'exhausted' in detail or 'balance' in detail:
        return 'quota'  # incl. Soniox 402 'organization_balance_exhausted'
    return 'provider_5xx'


# Deepgram and Parakeet refuse at connect time, so a returned socket is proof
# enough. Velma-2 accepts the upgrade and only then answers "Monthly usage limit
# reached.", so a Modulate socket is not evidence that the session is served.
_DEEPGRAM_REJECTION_LOG_WINDOW_SECONDS: Final[float] = 10.0
_last_deepgram_log_rejection: list = [0.0, '']  # [monotonic ts, newest SDK ERROR text]


class _DeepgramRejectionCapture(logging.Handler):
    """Remember the newest ERROR the Deepgram SDK emits (process-wide).

    The SDK catches the WebSocket handshake failure internally: it logs
    "server rejected WebSocket connection: HTTP 402" and ``start()`` just
    returns ``False``, so the account-level rejection status is only visible
    to logging. One slot is enough — consecutive connects overwrite it.
    """

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno >= logging.ERROR:
            _last_deepgram_log_rejection[:] = [time.monotonic(), record.getMessage()]


logging.getLogger('deepgram').addHandler(_DeepgramRejectionCapture())


class ProviderAccountRejection(RuntimeError):
    """A provider refused this session for account-level reasons, not per-connect health.

    HTTP 402 (payment required / balance exhausted) is deterministic for the whole
    credential: no amount of connect retries can converge, so an account cooldown
    (default 30m, vs the 30s connect cooldown) must hold the provider out of
    selection instead of re-dialing a rejected account every session (#11695
    recurrence 2026-09-14..18: a spent managed Deepgram key burned ~90k ERROR
    lines/hour for 4 days).
    """

    def __init__(self, provider: str, status: str) -> None:
        self.provider = provider
        self.status = status
        super().__init__(f'{provider} rejected the session at account level: {status}')


def _classify_provider_account_rejection(provider: str, detail: str) -> Optional[ProviderAccountRejection]:
    """Return a typed account rejection when the failure text is account-level (HTTP 402)."""
    if re.search(r'HTTP\s*402(?!\d)', detail, re.IGNORECASE):
        return ProviderAccountRejection(provider, 'HTTP 402 payment required')
    return None


_POST_CONNECT_REJECTING_PRIMARIES: Final = frozenset({STTService.modulate})


async def _primary_is_serving(primary_service: STTService, socket: STTSocket) -> bool:
    """Return whether a connected primary is actually serving the session.

    Only providers that reject after the upgrade pay the liveness grace, so live
    session setup keeps its hot path for the providers that fail at connect.
    """
    if primary_service not in _POST_CONNECT_REJECTING_PRIMARIES:
        return True
    return await fallback_socket_is_serving(socket)


async def _connect_serving_fallback(
    connect: Callable[[], Awaitable[Optional[STTSocket]]], service: STTService, *, close_on_cancel: bool = False
) -> STTSocket:
    """Connect a fallback provider and prove it is actually serving before adopting it."""

    def _record_failure(reason: str) -> None:
        record_stt_provider_connect(provider=service.value, outcome=CONNECT_FAILURE, reason=reason)

    try:
        socket = await connect()
    except ProviderAccountRejection:
        _record_failure('quota')
        raise
    except (asyncio.TimeoutError, TimeoutError):
        _record_failure('timeout')
        raise
    except ParakeetConnectionError as error:
        _record_failure(error.reason)
        raise
    except Exception as error:
        _record_failure(_fallback_failure_reason(error))
        raise
    if socket is None:
        _record_failure('config_incomplete')
        raise RuntimeError(f'{service.value} returned no socket')
    try:
        serving = await fallback_socket_is_serving(socket)
    except asyncio.CancelledError:
        if close_on_cancel:
            await abort_replay_socket(socket)
        raise
    if not serving:
        detail = getattr(socket, 'death_reason', None) or 'stream rejected'
        typed = getattr(socket, 'typed_death_reason', None)
        _record_failure(typed if isinstance(typed, str) else _fallback_failure_reason(RuntimeError(detail)))
        close_rejected_socket(socket)
        raise RuntimeError(f'{service.value} rejected the stream: {detail}')
    # A serving leg is positive evidence about the provider: let its own
    # circuit close (e.g. an account-rejection half-open probe that succeeds
    # right after the bill was paid). ``serving=True`` because this helper
    # only reaches here after proving the socket actually serves — evidence
    # strong enough to close even a serve-death bench.
    _circuit_for_primary(service).record_success(serving=True)
    record_stt_provider_connect(provider=service.value, outcome=CONNECT_SUCCESS)
    return socket


async def connect_stt_socket_with_fallback(
    *,
    primary_service: STTService,
    connect_primary: Callable[[], Awaitable[Optional[STTSocket]]],
    connect_modulate: Optional[Callable[[], Awaitable[Optional[STTSocket]]]] = None,
    connect_deepgram: Optional[Callable[[], Awaitable[Optional[STTSocket]]]] = None,
    connect_parakeet: Optional[Callable[[], Awaitable[Optional[STTSocket]]]] = None,
    connect_soniox: Optional[Callable[[], Awaitable[Optional[STTSocket]]]] = None,
    failed: Optional[set[str]] = None,
    use_config: Optional[bool] = None,
    routing_uid: Optional[str] = None,
    routing_language: Optional[str] = None,
    routing_languages: tuple[str, ...] = (),
    routing_models: dict[str, str | None] | None = None,
    failed_targets: set[str] | None = None,
    close_on_cancel: bool = False,
) -> Tuple[STTSocket, STTService]:
    """Connect a serving provider; see ARCHITECTURE.md (incident history)."""
    if configured_chain_enabled() if use_config is None else use_config:
        from utils.stt.live_chain import connect_configured_chain

        return await connect_configured_chain(
            primary_service=primary_service,
            connect_primary=connect_primary,
            callbacks={
                STTService.modulate: connect_modulate,
                STTService.deepgram: connect_deepgram,
                STTService.parakeet: connect_parakeet,
                STTService.soniox: connect_soniox,
            },
            failed=failed if failed is not None else set(),
            models=service_models(stt_service_models),
            routing_uid=routing_uid,
            routing_language=routing_language,
            routing_languages=routing_languages,
            routing_models=routing_models,
            failed_targets=failed_targets,
        )
    circuit = _circuit_for_primary(primary_service)

    def legacy_identity(service: STTService) -> str:
        if service.value == 'parakeet':
            return (routing_models or {}).get('parakeet') or 'parakeet'
        return DEFAULT_IDS.get(service.value) or service.value

    recovery_on = recovery_enabled()
    recovery = current_recovery.get() if recovery_on else None

    reason = 'circuit_open'
    capacity_subtype: str | None = None
    typed_connect_reason: Optional[str] = None
    primary_identity = legacy_identity(primary_service)
    if recovery is not None and not recovery.can_attempt(primary_identity):
        primary_permitted = False
    else:
        primary_permitted = circuit.allow_request()
    if primary_permitted:
        socket = None
        try:
            if recovery is not None:
                recovery.reserve(primary_identity, primary_service.value)
            dial_budget = recovery.dial_budget() if recovery is not None else None
            if dial_budget is not None:
                async with asyncio.timeout(dial_budget):
                    socket = await connect_primary()
            else:
                socket = await connect_primary()
            if socket is None:
                reason = 'config_incomplete'
                circuit.record_failure(error_class=reason)
            elif primary_service is STTService.modulate and circuit.state == 'half_open':
                # This probe was admitted under a serve-error bench. The
                # breaker must re-close on real serving evidence — a
                # transcript segment or the stream's done frame — never on
                # the 0.3s liveness grace alone, which a doomed stream passes
                # before the provider fault kills it mid-session. Attached
                # BEFORE the grace so a transcript arriving inside the grace
                # still lands (the evidence must never fire into a noop).
                attach = getattr(socket, 'set_health_callbacks', None)
                if callable(attach):
                    on_serving, _on_released = circuit.replacement_callbacks(serving=True)
                    attach(on_serving, _on_released)
                if await _primary_is_serving(primary_service, socket):
                    circuit.record_success()
                    record_stt_provider_connect(provider=primary_service.value, outcome=CONNECT_SUCCESS)
                    return socket, primary_service
                # The grace observed the probe dying: the same rejected-stream
                # handling as the healthy path below.
                detail = getattr(socket, 'death_reason', None) or 'stream rejected'
                typed_probe_death = getattr(socket, 'typed_death_reason', None)
                if isinstance(typed_probe_death, str):
                    typed_connect_reason = typed_probe_death
                close_rejected_socket(socket)
                if recovery_on and typed_probe_death == PROVIDER_RATE_LIMITED:
                    reason = 'provider_429'
                    circuit.release_probe()
                else:
                    reason = _fallback_failure_reason(RuntimeError(detail))
                    circuit.record_failure(error_class=reason)
            elif await _primary_is_serving(primary_service, socket):
                circuit.record_success()
                record_stt_provider_connect(provider=primary_service.value, outcome=CONNECT_SUCCESS)
                return socket, primary_service
            else:
                # The primary took the session and then refused it. Release the
                # socket and walk the chain instead of serving a dead stream.
                detail = getattr(socket, 'death_reason', None) or 'stream rejected'
                typed_death = getattr(socket, 'typed_death_reason', None)
                if isinstance(typed_death, str):
                    typed_connect_reason = typed_death
                close_rejected_socket(socket)
                if recovery_on and typed_death == PROVIDER_RATE_LIMITED:
                    reason = 'provider_429'
                    circuit.release_probe()
                else:
                    reason = _fallback_failure_reason(RuntimeError(detail))
                    circuit.record_failure(error_class=reason)
        except asyncio.CancelledError:
            if close_on_cancel:
                circuit.release_probe()
                if socket is not None:
                    await abort_replay_socket(socket)
            raise
        except DeepgramConnectionRejection:
            # A typed, non-retryable account refusal (HTTP 401/402/403) keeps
            # its class for the fallback legs and the circuit: mapping it to
            # the generic 'provider_5xx' made the true cause unrecoverable
            # from stt_selection telemetry (the 2026-09-18 HTTP 402 incident
            # was only diagnosable from the raw SDK error lines).
            reason = 'auth'
            circuit.record_failure(error_class=reason)
        except ParakeetConnectionError as error:
            reason = error.reason
            capacity_subtype = error.capacity_subtype if reason == 'capacity_full' else None
            if reason in EXPECTED_REJECTIONS:
                circuit.record_rejection(reason)
            else:
                circuit.record_failure(error_class=reason)
        except ProviderAccountRejection as error:
            # A deepgram primary hitting its own account rejection: the primary
            # circuit IS the rejected provider's, so the account cooldown holds
            # here too, and selection walks the configured fallbacks.
            reason = 'quota'
            circuit.record_account_rejection(error_class='quota')
            logger.warning(
                '%s is rejecting sessions at account level (%s); holding it out for the account cooldown',
                error.provider,
                error.status,
            )
        except ModulateConnectionRejection as error:
            # Velma answered the upgrade with account state. Budget is
            # deterministic until the account is funded, so the account bench
            # holds Modulate out instead of the 30s connect cooldown re-dialing
            # a dead account every session; a plain 429 stays connect-health
            # evidence for the selection bench.
            reason = error.reason
            if reason == PROVIDER_BUDGET_EXHAUSTED:
                circuit.record_account_rejection(error_class=reason)
            else:
                circuit.record_failure(error_class=reason)
        except (asyncio.TimeoutError, TimeoutError):
            reason = 'timeout'
            circuit.record_failure(error_class=reason)
        except Exception as error:
            reason = _fallback_failure_reason(error)
            if recovery_on and reason == 'provider_429':
                circuit.release_probe()
            else:
                circuit.record_failure(error_class=reason)
        # One attempt, one increment: the not-serving branches left their typed
        # death reason in typed_connect_reason, everything else lands here with
        # the bounded `reason` the except chain already computed.
        record_stt_provider_connect(
            provider=primary_service.value, outcome=CONNECT_FAILURE, reason=typed_connect_reason or reason
        )

    # Legacy order is retained while the configured chain is dark.
    ordered: List[Tuple[STTService, Optional[Callable[[], Awaitable[Optional[STTSocket]]]]]] = [
        (STTService.modulate, connect_modulate),
        (STTService.deepgram, connect_deepgram),
        (STTService.parakeet, connect_parakeet),
    ]
    candidates: List[Tuple[STTService, Callable[[], Awaitable[Optional[STTSocket]]]]] = [
        (service, connect)
        for service, connect in ordered
        if connect is not None and service != primary_service
        # A fallback leg whose credential is rejecting at account level
        # (HTTP 402 — deterministic until the bill is paid) is skipped, not
        # dialed: re-offering a provider the account bench condemned is what
        # kept re-dialing a spent Deepgram key (#11695 recurrence 2026-09).
        # Serve-death and connect benches stay ignorable here — the legacy
        # lane's fixed-order contract dials through them. Read-only check: a
        # leg dial must not claim the half-open probe slot that belongs to
        # the primary path.
        and _circuit_for_primary(service).account_cooldown_elapsed()
        and (recovery is None or recovery.can_attempt(legacy_identity(service)))
    ]

    from_mode = primary_service.value
    for service, connect in candidates:
        try:
            if recovery is not None:
                recovery.reserve(legacy_identity(service), service.value)
            dial_budget = recovery.dial_budget() if recovery is not None else None
            if dial_budget is not None:
                async with asyncio.timeout(dial_budget):
                    fallback_socket = await _connect_serving_fallback(connect, service, close_on_cancel=close_on_cancel)
            else:
                fallback_socket = await _connect_serving_fallback(connect, service, close_on_cancel=close_on_cancel)
        except ProviderAccountRejection as error:
            service_circuit = _circuit_for_primary(service)
            service_circuit.record_account_rejection(error_class='quota')
            logger.warning(
                '%s is rejecting sessions at account level (%s); holding it out of fallback for %ds',
                error.provider,
                error.status,
                int(service_circuit.account_cooldown_seconds_remaining),
            )
            record_fallback(
                component='stt_selection',
                from_mode=from_mode,
                to_mode=service.value,
                reason=reason,
                outcome='exhausted',
                **capacity_fallback_kwargs(capacity_subtype),
            )
            if service == candidates[-1][0]:
                raise
            from_mode = service.value
            reason = 'quota'
            continue
        except ModulateConnectionRejection as error:
            # Same account-bench treatment the ProviderAccountRejection leg gets:
            # a budget-refusing Modulate must not be re-dialled as a later
            # fallback leg for the account cooldown (candidates gate on
            # account_cooldown_elapsed above).
            service_circuit = _circuit_for_primary(service)
            if error.reason == PROVIDER_BUDGET_EXHAUSTED:
                service_circuit.record_account_rejection(error_class=error.reason)
            record_fallback(
                component='stt_selection',
                from_mode=from_mode,
                to_mode=service.value,
                reason=reason,
                outcome='exhausted',
                **capacity_fallback_kwargs(capacity_subtype),
            )
            if service == candidates[-1][0]:
                raise
            from_mode = service.value
            reason = error.reason
            capacity_subtype = None
            continue
        except Exception as error:
            record_fallback(
                component='stt_selection',
                from_mode=from_mode,
                to_mode=service.value,
                reason=reason,
                outcome='exhausted',
                **capacity_fallback_kwargs(capacity_subtype),
            )
            if service == candidates[-1][0]:
                raise
            from_mode = service.value
            reason = _fallback_failure_reason(error)
            capacity_subtype = None
            continue

        record_fallback(
            component='stt_selection',
            from_mode=from_mode,
            to_mode=service.value,
            reason=reason,
            outcome='recovered',
            **capacity_fallback_kwargs(capacity_subtype),
        )
        return fallback_socket, service

    raise RuntimeError('No STT fallback provider was configured')


async def drain_stt_socket(socket: STTSocket) -> None:
    """Await a serving socket's tail drain, with a synchronous close fallback."""
    drain_and_close = getattr(socket, 'drain_and_close', None)
    if not callable(drain_and_close):
        socket.finish()
        return
    drain_result = drain_and_close()
    if inspect.isawaitable(drain_result):
        await drain_result
        return
    logger.warning('STT provider lacks async tail drain')
    socket.finish()


# Compatibility export for callers. Its value is owned by stt_provider_policy.
DEFAULT_STT_SERVICE_MODELS = default_models_for_surface(STTServingSurface.STREAMING)
stt_service_models = os.getenv('STT_SERVICE_MODELS', ','.join(DEFAULT_STT_SERVICE_MODELS)).split(',')


def validate_streaming_stt_env(env: Any = None) -> None:
    """Fail listen/pusher startup when soniox is listed without a key.

    Selection already skips an empty key, but the listed slot still looks like
    a next hop in the documented chain. Do not print secret values.
    """
    source = os.environ if env is None else env
    from config.live_stt_gpu_fleet import gpu_fleet_off

    models = source.get('STT_SERVICE_MODELS', ','.join(DEFAULT_STT_SERVICE_MODELS))
    listed = [model.strip() for model in models.split(',') if model.strip()]
    if ('soniox' in listed or gpu_fleet_off(source)) and not (source.get('SONIOX_API_KEY') or '').strip():
        raise RuntimeError(
            'STT_SERVICE_MODELS lists soniox but SONIOX_API_KEY is empty; '
            'remove soniox from the serving chain or set the key'
        )
    # Deepgram retired 2026-08-27 (no contract); do not route or add keys. A
    # legacy dg-* slot is inert (policy refuses to admit it), so this is a loud
    # startup error rather than a crash: remove the slot.
    retired = [model for model in listed if model.startswith('dg-')]
    if retired:
        logger.error('STT_SERVICE_MODELS lists retired Deepgram models %s; remove the slot', retired)


def modulate_is_configured_fallback(language: Optional[str]) -> bool:
    """Return whether Modulate may take over a session whose primary failed.

    ``STT_SERVICE_MODELS`` is an ordered preference list, so Modulate serves a
    failed primary only where the deployment actually lists it and Velma-2
    accepts the session language.
    """
    return (
        'modulate-velma-2' in (model.strip() for model in service_models(stt_service_models))
        and provider_is_enabled(MODULATE_PROVIDER, STTServingSurface.STREAMING)
        and modulate_supports_language(language)
    )


def deepgram_fallback_model(language: Optional[str]) -> Optional[str]:
    """Return the Deepgram model that may take over a session whose primary failed.

    Same contract as ``modulate_is_configured_fallback``, but it resolves a model
    rather than answering yes/no: a Modulate primary resolved ``stt_model`` and
    ``stt_language`` for Velma-2, so the caller has no Deepgram model to reuse and
    cannot know which ``dg-*`` deployment the runtime actually lists. ``None``
    means Deepgram must not be offered the session at all.
    """
    if not provider_is_enabled(deepgram_provider_for_runtime(is_dg_self_hosted), STTServingSurface.STREAMING):
        return None
    if not _deepgram_is_available():
        return None
    if language not in deepgram_nova3_multi_languages and language not in deepgram_nova3_languages:
        return None
    for model in (model.strip() for model in service_models(stt_service_models)):
        if model.startswith('dg-'):
            return model.replace('dg-', '', 1)
    return None


def parakeet_is_configured_fallback(language: Optional[str]) -> bool:
    """RNNT fallback eligibility, including the operator-restored model slot."""
    return (
        STTService.parakeet.value in (model.strip() for model in service_models(stt_service_models))
        and model_is_enabled('parakeet', STTServingSurface.STREAMING)
        and bool(os.getenv('HOSTED_PARAKEET_API_URL'))
        and parakeet_supports_language(STTServingSurface.STREAMING, language or 'en')
    )


def _stt_selection_from_mode(_language: str, base_lang: str) -> str:
    if base_lang and base_lang != 'en':
        return 'requested_non_en'
    return 'configured' if any(m.strip() for m in service_models(stt_service_models)) else 'none'


def _requested_stt_language(
    language: Optional[str], base_lang: str, *, multi_lang_enabled: bool, surface: STTServingSurface
) -> str:
    """Use auto-detect for live multi sessions; keep PTT's explicit language."""
    if base_lang == 'multi' or (
        surface == STTServingSurface.STREAMING
        and multi_lang_enabled
        and language
        and supports_live_multilingual_mode(language)
    ):
        return 'multi'
    return base_lang


def _models_with_preferred_service(
    models: List[str] | Tuple[str, ...], *, preferred_service: Optional[str], prefer_window: bool = False
) -> Tuple[str, ...]:
    """Honor a recognized client engine preference within the serving policy."""
    normalized_preference = 'parakeet-window' if prefer_window else (preferred_service or '').strip().lower()
    if not prefer_window and normalized_preference != STTService.parakeet.value:
        return tuple(models)
    return tuple(model for model in models if model.strip() == normalized_preference) + tuple(
        model for model in models if model.strip() != normalized_preference
    )


def get_stt_service_for_language(
    language: Optional[str],
    multi_lang_enabled: bool = True,
    *,
    surface: STTServingSurface = STTServingSurface.STREAMING,
    preferred_service: Optional[str] = None,
    exclude: frozenset[str] = frozenset(),
    window_uid: Optional[str] = None,
    language_profile: LiveLanguageProfile | None = None,
    prefer_window: bool = False,
) -> Tuple[Optional[STTService], Optional[str], Optional[str]]:
    """Select a surface-compatible provider; see ARCHITECTURE.md (incident history)."""
    prefer_window = bool(prefer_window and surface == STTServingSurface.STREAMING and window_uid)
    base_lang = normalized_stt_language(language) or 'en'
    requested_language = _requested_stt_language(
        language,
        base_lang,
        multi_lang_enabled=multi_lang_enabled,
        surface=surface,
    )
    if surface == STTServingSurface.STREAMING and prefer_hintable_soniox(
        language_profile,
        service_models(stt_service_models, surface=surface),
        exclude,
        lambda: _circuit_for_primary(STTService.soniox).cooldown_elapsed()
        and _circuit_for_primary(STTService.soniox).account_cooldown_elapsed(),
        preferred_service='parakeet' if prefer_window else preferred_service,
    ):
        return STTService.soniox, requested_language, 'soniox'

    def select(
        models: List[str] | Tuple[str, ...],
    ) -> Tuple[Optional[Tuple[STTService, str, str]], Optional[str]]:
        parakeet_fallback_reason: Optional[str] = None
        for model in _models_with_preferred_service(
            models, preferred_service=preferred_service, prefer_window=prefer_window
        ):
            model = model.strip()
            if provider_for_model_token(model) in exclude:
                continue
            if (
                model.startswith('dg-')
                and provider_is_enabled(deepgram_provider_for_runtime(is_dg_self_hosted), surface)
                and _deepgram_is_available()
            ):
                dg_model = model.replace('dg-', '', 1)
                if multi_lang_enabled and language in deepgram_nova3_multi_languages:
                    return (STTService.deepgram, 'multi', dg_model), parakeet_fallback_reason
                if language in deepgram_nova3_languages:
                    return (STTService.deepgram, language, dg_model), parakeet_fallback_reason
                continue
            if (
                model == 'parakeet-window'
                and surface == STTServingSurface.STREAMING
                and model_is_enabled(model, surface)
            ):
                if not window_allocation(window_uid):
                    parakeet_fallback_reason = 'allocation_rejected'
                elif not window_language_supported(language, requested_language):
                    parakeet_fallback_reason = 'capability_mismatch'
                elif parakeet_window_endpoint():
                    return (STTService.parakeet, requested_language, model), parakeet_fallback_reason
                else:
                    parakeet_fallback_reason = 'config_incomplete'
            if model == 'parakeet':
                if model_is_enabled(model, surface) and os.getenv('HOSTED_PARAKEET_API_URL'):
                    if parakeet_supports_language(surface, requested_language):
                        return (STTService.parakeet, requested_language, 'parakeet'), parakeet_fallback_reason
                    else:
                        parakeet_fallback_reason = 'capability_mismatch'
                else:
                    parakeet_fallback_reason = 'config_incomplete'
            if (
                model == 'modulate-velma-2'
                and provider_is_enabled(MODULATE_PROVIDER, surface)
                and modulate_supports_language(requested_language)
            ):
                return (STTService.modulate, requested_language, 'velma-2'), parakeet_fallback_reason
            if model == 'soniox' and provider_is_enabled(SONIOX_PROVIDER, surface) and os.getenv('SONIOX_API_KEY'):
                return (STTService.soniox, requested_language, 'soniox'), parakeet_fallback_reason
        return None, parakeet_fallback_reason

    prefers_parakeet = prefer_window or (preferred_service or '').strip().lower() == STTService.parakeet.value

    def record_selected_fallback(
        selected: Tuple[STTService, str, str], *, used_default: bool, parakeet_fallback_reason: Optional[str]
    ) -> None:
        if selected[0] != STTService.parakeet and (prefers_parakeet or parakeet_fallback_reason):
            record_fallback(
                component='stt_selection',
                from_mode=STTService.parakeet.value,
                to_mode=selected[0].value,
                reason=parakeet_fallback_reason
                or (
                    'capability_mismatch'
                    if not parakeet_supports_language(surface, requested_language)
                    else 'config_incomplete'
                ),
                outcome='degraded',
            )
        elif used_default:
            record_fallback(
                component='stt_selection',
                from_mode=_stt_selection_from_mode(language or '', base_lang),
                to_mode=selected[0].value,
                reason='config_incomplete',
                outcome='degraded',
            )

    models = service_models(stt_service_models, surface=surface)
    if configured_chain_enabled() and window_uid is None:
        models = [model for model in models if model.strip() != 'parakeet-window']
    selected, parakeet_fallback_reason = select(models)
    if selected is not None:
        record_selected_fallback(selected, used_default=False, parakeet_fallback_reason=parakeet_fallback_reason)
        return selected

    selected, parakeet_fallback_reason = select(
        () if window_uid is not None and configured_chain_enabled() else default_models_for_surface(surface)
    )
    if selected is not None:
        record_selected_fallback(selected, used_default=True, parakeet_fallback_reason=parakeet_fallback_reason)
        return selected

    record_fallback(
        component='stt_selection',
        from_mode=_stt_selection_from_mode(language or '', base_lang),
        to_mode='unavailable',
        reason='capability_mismatch',
        outcome='exhausted',
    )
    return None, None, None


# The endpoint is always set explicitly, never the SDK default.
DEEPGRAM_CLOUD_ENDPOINT: Final = 'https://api.deepgram.com'

is_dg_self_hosted = os.getenv('DEEPGRAM_SELF_HOSTED_ENABLED', '').lower() == 'true'
deepgram: Optional[DeepgramClient] = None


def _deepgram_options(endpoint: str) -> DeepgramClientOptions:
    """Build options per client, pinned to an endpoint, never the SDK default.

    DeepgramClient.__init__ writes its key into what it is handed, so a shared
    object strands the managed client on whichever BYOK key came last.

    The option value MUST be the boolean ``True``: the SDK checks it two ways
    on the same connect (deepgram-sdk 4.8.1) — the shared websocket base class
    tests truthiness (``options.get(..., False)``) and raises, but the
    ``ListenWebSocketClient.start`` wrapper that actually serves sessions
    re-tests with an identity comparison (``... is True``) and silently
    swallows the exception back into ``start() is False`` when handed the
    string ``"true"``. That swallow is what made a deterministic HTTP 402
    account refusal look like a retryable 'start returned False' (three
    identical attempts per session, ~4.2k log errors per 30m, 2026-09-18)."""
    options = DeepgramClientOptions(options={"termination_exception_connect": True})
    options.url = endpoint
    return options


def _require_self_hosted_deepgram_endpoint(endpoint: str) -> str:
    """Reject the hosted endpoint where a self-hosted one was promised.

    Falling back to the hosted API would bill the wrong account and hide a
    broken self-hosted deployment behind working transcription.
    """
    if not endpoint:
        raise ValueError("DEEPGRAM_SELF_HOSTED_URL must be set when DEEPGRAM_SELF_HOSTED_ENABLED is true")
    if urllib.parse.urlparse(endpoint).hostname == 'api.deepgram.com':
        raise ValueError('DEEPGRAM_SELF_HOSTED_URL must not point to api.deepgram.com')
    return endpoint


_managed_deepgram_lock = threading.RLock()
_managed_deepgram_ready = False


def _build_managed_deepgram_client() -> Optional[DeepgramClient]:
    """Build the account-owned client, or None when no credential is configured."""
    if is_dg_self_hosted:
        endpoint = _require_self_hosted_deepgram_endpoint(os.getenv('DEEPGRAM_SELF_HOSTED_URL') or '')
        logger.info(f'Using Deepgram self-hosted at: {endpoint}')
        return DeepgramClient(os.getenv('DEEPGRAM_API_KEY') or '', _deepgram_options(endpoint))
    api_key = os.getenv('DEEPGRAM_API_KEY')
    if not api_key:
        return None
    logger.info('Using Deepgram hosted API')
    return DeepgramClient(api_key, _deepgram_options(DEEPGRAM_CLOUD_ENDPOINT))


def _managed_deepgram_client() -> Optional[DeepgramClient]:
    """Return the account client, constructing it on first use.

    Deferred so importing this module never depends on Deepgram configuration:
    schema export, test collection and other non-serving entry points import it
    without credentials. Mirrors the lazy client in ``utils/stt/pre_recorded.py``.
    """
    global deepgram, _managed_deepgram_ready
    if _managed_deepgram_ready:
        return deepgram
    with _managed_deepgram_lock:
        if not _managed_deepgram_ready:
            deepgram = _build_managed_deepgram_client()
            _managed_deepgram_ready = True
    return deepgram


def _deepgram_is_available() -> bool:
    """Return whether this request could reach Deepgram at all.

    A BYOK user brings their own credential, so Deepgram stays selectable on a
    runtime that has no account key of its own.
    """
    return _managed_deepgram_client() is not None or bool(get_byok_key('deepgram'))


@live_provider('deepgram', 2)
async def process_audio_dg(
    stream_transcript: Callable[[List[Dict[str, Any]]], None],
    language: str,
    sample_rate: int,
    channels: int,
    model: str = 'nova-3',
    keywords: Optional[List[str]] = None,
    is_active: Optional[Callable[[], bool]] = None,
) -> Optional[SafeDeepgramSocket]:
    logger.info(f'process_audio_dg {language} {sample_rate} {channels}')

    def on_message(self: Any, result: Any, **kwargs: Any) -> None:
        sentence = result.channel.alternatives[0].transcript
        if len(sentence) == 0:
            return
        segments: List[Dict[str, Any]] = []
        for word in result.channel.alternatives[0].words:
            if not segments:
                segments.append(
                    {
                        'speaker': f"SPEAKER_{word.speaker}",
                        'start': word.start,
                        'end': word.end,
                        'text': word.punctuated_word,
                        'is_user': False,
                        'person_id': None,
                    }
                )
            else:
                last_segment = segments[-1]
                if last_segment['speaker'] == f"SPEAKER_{word.speaker}":
                    last_segment['text'] += f" {word.punctuated_word}"
                    last_segment['end'] = word.end
                else:
                    segments.append(
                        {
                            'speaker': f"SPEAKER_{word.speaker}",
                            'start': word.start,
                            'end': word.end,
                            'text': word.punctuated_word,
                            'is_user': False,
                            'person_id': None,
                        }
                    )
            remember_provider_word(segments[-1], word.start, word.end, word.punctuated_word)

        stream_transcript(segments)

    def on_error(self: Any, error: Any, **kwargs: Any) -> None:
        logger.error('Deepgram error: %s', sanitize_provider_error(error))

    logger.info("Connecting to Deepgram")  # Log before connection attempt
    dg_connection = await connect_to_deepgram_with_backoff(
        on_message, on_error, language, sample_rate, channels, model, keywords or [], is_active=is_active
    )

    if dg_connection is None:
        return None

    # Always wrap with SafeDeepgramSocket for dead-connection detection (#5870)
    try:
        wire_meter = create_wire_meter('deepgram', sample_rate, channels)
        # SDK send() returns True even for some closed-socket exceptions. Count
        # below that handler, only after the actual synchronous websocket write.
        if (
            wire_meter is not None
            and wire_meter.telemetry is not None
            and getattr(dg_connection, '_socket', None) is not None
        ):
            dg_connection._socket = MeteredSyncTransport(dg_connection._socket, wire_meter)
    except Exception:
        pass  # Instrumentation cannot reject an established provider socket.
    safe_conn = SafeDeepgramSocket(dg_connection)

    # Register close-reason handlers that feed into SafeDeepgramSocket
    def on_dg_close(self: Any, close: Any, **kwargs: Any) -> None:
        reason = f'DG close event: {close}'
        logger.info('Deepgram connection closed: %s', sanitize_provider_error(close))
        safe_conn.set_close_reason(reason)

    def on_dg_error(self: Any, error: Any, **kwargs: Any) -> None:
        reason = f'DG error event: {error}'
        logger.warning('Deepgram error (close-reason capture): %s', sanitize_provider_error(error))
        safe_conn.set_close_reason(reason)

    dg_connection.on(LiveTranscriptionEvents.Close, on_dg_close)
    dg_connection.on(LiveTranscriptionEvents.Error, on_dg_error)

    return safe_conn


async def connect_to_deepgram_with_backoff(
    on_message: Callable[..., Any],
    on_error: Callable[..., Any],
    language: str,
    sample_rate: int,
    channels: int,
    model: str,
    keywords: List[str] = [],
    retries: int = 3,
    is_active: Optional[Callable[[], bool]] = None,
) -> Optional[Any]:
    logger.info("connect_to_deepgram_with_backoff")
    for attempt in range(retries):
        if is_active is not None and not is_active():
            logger.warning("Session ended, aborting Deepgram retry")
            return None
        try:
            # The SDK swallows the handshake status and start() just returns False, so the
            # newest ERROR it logged is the only signal that this is an account-level
            # rejection (HTTP 402) rather than a per-connect health failure.
            logged_ts, logged_text = _last_deepgram_log_rejection
            if time.monotonic() - logged_ts <= _DEEPGRAM_REJECTION_LOG_WINDOW_SECONDS:
                rejection = _classify_provider_account_rejection('deepgram', logged_text)
                if rejection is not None:
                    logger.error(
                        'Deepgram rejected the connect at account level (%s); not retrying',
                        rejection.status,
                    )
                    raise rejection
            dial_task = asyncio.ensure_future(
                run_blocking(
                    sync_executor,
                    connect_to_deepgram,
                    on_message,
                    on_error,
                    language,
                    sample_rate,
                    channels,
                    model,
                    keywords,
                )
            )
            try:
                result = await asyncio.shield(dial_task)
            except asyncio.CancelledError:

                def _close_late_deepgram(done_task: asyncio.Future[Any]) -> None:
                    if done_task.cancelled():
                        return
                    try:
                        conn = done_task.result()
                    except Exception:
                        return
                    if conn is not None:
                        try:
                            sync_executor.submit(conn.finish)
                        except Exception:
                            try:
                                conn.finish()
                            except Exception:
                                pass

                dial_task.add_done_callback(_close_late_deepgram)
                raise
            if result is not None:
                return result
            # start() returned False — retry unless this is the last attempt
            if attempt == retries - 1:
                logger.error('Deepgram start() returned False on all %d attempts — giving up', retries)
                return None
            logger.warning('Deepgram start() returned False (attempt %d/%d), retrying...', attempt + 1, retries)
        except ProviderAccountRejection:
            # Account-level rejections are deterministic (spent key / unpaid
            # balance): retrying the same request cannot converge and only
            # multiplies the error volume. Surface it to the fallback chain.
            raise
        except DeepgramConnectionRejection as error:
            # A typed provider answer that no same-call retry can change
            # (HTTP 401/402/403 auth or billing refusal): retrying inside
            # this call only multiplies the log volume and delays failover
            # by the full backoff ladder. Surface the terminal rejection
            # immediately so the caller's provider chain moves on (2026-09-18
            # prod: the account's hosted key answered HTTP 402 for 12+h and
            # this loop tripled every rejection into both SDK error lines
            # plus a start()-returned-False line per session).
            logger.error(
                'Deepgram connect rejected terminally after %d attempt(s): %s',
                attempt + 1,
                sanitize_provider_error(error),
            )
            raise
        except Exception as error:
            logger.error('An error occurred: %s', sanitize_provider_error(error))
            if attempt == retries - 1:  # Last attempt
                raise
        backoff_delay = calculate_backoff_with_jitter(attempt)
        logger.warning(f"Waiting {backoff_delay:.0f}ms before next retry...")
        await asyncio.sleep(backoff_delay / 1000)  # Convert ms to seconds for sleep

    raise Exception(f'Could not open socket: All retry attempts failed.')


def _dg_keywords_set(options: LiveOptions, keywords: List[str]):
    if options.model in ['nova-3']:
        options.keyterm = keywords
        return options

    options.keywords = keywords
    return options


def _deepgram_client_for_request() -> DeepgramClient:
    """Return the Deepgram client for the current request.

    BYOK users pay Deepgram directly, so their key serves their requests.
    Self-hosted has no per-user billing and ignores BYOK.
    """
    managed = _managed_deepgram_client()
    if is_dg_self_hosted:
        if managed is None:
            raise RuntimeError('Self-hosted Deepgram is not configured')
        return managed
    byok = get_byok_key('deepgram')
    if byok:
        return DeepgramClient(byok, _deepgram_options(DEEPGRAM_CLOUD_ENDPOINT))
    if managed is None:
        raise RuntimeError('Deepgram is not configured; set DEEPGRAM_API_KEY or provide a BYOK key')
    return managed


def connect_to_deepgram(
    on_message: Callable[..., Any],
    on_error: Callable[..., Any],
    language: str,
    sample_rate: int,
    channels: int,
    model: str,
    keywords: List[str] = [],
) -> Optional[Any]:
    try:
        dg_connection: Any = _deepgram_client_for_request().listen.websocket.v("1")
        dg_connection.on(LiveTranscriptionEvents.Transcript, on_message)
        dg_connection.on(LiveTranscriptionEvents.Error, on_error)

        def on_open(self: Any, open: Any, **kwargs: Any) -> None:
            logger.info("Connection Open")

        def on_metadata(self: Any, metadata: Any, **kwargs: Any) -> None:
            pass

        def on_speech_started(self: Any, speech_started: Any, **kwargs: Any) -> None:
            logger.info("Speech Started")

        def on_utterance_end(self: Any, utterance_end: Any, **kwargs: Any) -> None:
            pass

        def on_close(self: Any, close: Any, **kwargs: Any) -> None:
            logger.info("Connection Closed")

        def on_unhandled(self: Any, unhandled: Any, **kwargs: Any) -> None:
            logger.error('Unhandled Websocket Message: %s', sanitize_provider_error(unhandled))

        dg_connection.on(LiveTranscriptionEvents.Open, on_open)
        dg_connection.on(LiveTranscriptionEvents.Metadata, on_metadata)
        dg_connection.on(LiveTranscriptionEvents.SpeechStarted, on_speech_started)
        dg_connection.on(LiveTranscriptionEvents.UtteranceEnd, on_utterance_end)
        dg_connection.on(LiveTranscriptionEvents.Close, on_close)
        dg_connection.on(LiveTranscriptionEvents.Unhandled, on_unhandled)
        options = LiveOptions(
            punctuate=True,
            no_delay=True,
            endpointing=300,
            language=language,
            interim_results=False,
            smart_format=True,
            profanity_filter=False,
            diarize=True,
            filler_words=should_preserve_filler_words(language),
            channels=channels,
            multichannel=channels > 1,
            model=model,
            sample_rate=sample_rate,
            encoding='linear16',
        )
        # `keywords` can be None (e.g. the multi-channel / phone-call path opens the
        # socket without passing a vocabulary list). Guard against `len(None)`, which
        # previously raised "object of type 'NoneType' has no len()" and aborted the
        # socket open, leaving the client stuck in a reconnect loop.
        if keywords:
            options = _dg_keywords_set(options, keywords)

        result: Any = dg_connection.start(options)
        logger.info(f'Deepgram connection started: {result}')
        if not result:
            logger.error('Deepgram connection start() returned False — connection not established')
            return None
        return dg_connection
    except websockets.exceptions.WebSocketException as e:
        status = deepgram_rejection_status(e)
        if status is not None:
            # The endpoint answered the upgrade with a deterministic
            # account-state refusal (401 invalid key, 402 billing, 403
            # forbidden). Keep it typed so the retry loop can stop wasting
            # its budget and the fallback chain can name the reason.
            if status == 402:
                record_stt_stream_close(provider=STTService.deepgram.value, reason=PROVIDER_BUDGET_EXHAUSTED)
            elif configured_chain_enabled():
                record_stt_stream_close(provider=STTService.deepgram.value, reason=PROVIDER_AUTH_REJECTED)
            raise DeepgramConnectionRejection(f'Could not open socket: HTTP {status} {e}', status_code=status) from e
        raise Exception(f'Could not open socket: WebSocketException {e}')
    except Exception as e:
        raise Exception(f'Could not open socket: {e}')
