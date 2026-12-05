"""Independent, bounded audio LID before unknown-language Parakeet selection.

API contract: https://docs.modulate.ai/api-reference/language-detection/batch
No recognizer text participates in the decision. Errors/uncertainty stay multilingual.
"""

from dataclasses import dataclass, replace
import hashlib
from io import BytesIO
import math
import os
import wave

import httpx
from prometheus_client import Counter

from config.prerecorded_language import (
    MIN_AUDIO_LID_CONFIDENCE,
    audio_lid_confidence_floor,
    language_class,
    language_gate_confident_skip,
    language_gate_shadow_enabled,
    language_guard_enabled,
    self_lid_confidence_floor,
)
from config.stt_provider_policy import MODULATE_SUPPORTED_LANGUAGES, normalized_stt_language
from utils.stt.prerecorded_deadline import probe_timeout
from utils.stt import language_gate
from utils.stt.prerecorded_health import CREDIT_AUTH, PROVIDER_ERROR, note_provider_failure
from utils.stt.vendor_guard import (
    ENDPOINT_LID,
    breaker_allows,
    is_quota_error,
    record_breaker_other_failure,
    record_breaker_quota_error,
    record_breaker_success,
    record_vendor_burn,
    record_vendor_payload,
)

MAX_PROBE_SECONDS = 30
# Speech-first LID (reliability experiment ``speech_first_lid``): a unit with less strict-VAD speech than this is
# silence for routing. On owner audio every non-English vendor verdict came from such probes (0 s: en 81%, ja 9%,
# nb/sv 8%; under 1 s: ja 53%), and the multilingual recognizer invents text on them. Self-LID never calls
# less than this Parakeet-safe either (SELF_LID_MIN_SECONDS).
SPEECH_FLOOR_SECONDS = 1.0
# Strict VAD scans at most this much of a unit; a longer unit without speech in it keeps today's raw probe.
SPEECH_SCAN_SECONDS = 600
# A silent unit has no language. It goes to Parakeet, which returns nothing for noise: the declared language when
# Parakeet serves it, else this one (it only selects the engine; Parakeet's output is not conditioned on it).
SILENT_UNIT_LANGUAGE = 'en'
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024
MIN_CONFIDENCE = MIN_AUDIO_LID_CONFIDENCE
LID_URL = 'https://platform.modulate.ai/api/velma-2-language-detection-batch'


def _finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


DETECTIONS = Counter(
    'omi_batch_pipeline_language_detection_total', 'Independent audio LID routing', ['detected_language', 'decision']
)
PROBE_SECONDS = Counter(
    'omi_batch_pipeline_language_probe_audio_seconds_total', 'Bounded paid audio LID samples', ['outcome']
)
PROBE_OUTCOMES = Counter('omi_batch_pipeline_language_probe_total', 'One outcome per LID probe call', ['outcome'])
# Sticky per-conversation multilingual decisions at sync intake: `reused` per unit that skipped its probe,
# `miss` and `read_error` per upload read, `recorded`, `fenced` and `write_error` per write attempt.
SPEECH_PROBES = Counter(
    'omi_batch_pipeline_speech_probe_total',
    'Speech-first LID: what strict VAD found in a unit before any language probe',
    ['surface', 'outcome'],
)
DECISION_REUSE = Counter(
    'omi_batch_pipeline_language_decision_reuse_total',
    'Per-conversation multilingual LID decisions reused instead of probing',
    ['outcome'],
)


@dataclass(frozen=True)
class LanguageDecision:
    language: str
    confidence: float
    evidence: str
    probe_seconds: float | None = None

    @property
    def parakeet_safe(self):
        confidence = self.confidence
        if not _finite_number(confidence) or not 0 <= confidence <= 1:
            return False
        if self.evidence == 'self_lid':
            # confidence is P(supported) over the Parakeet-25 set, not a top-1 score.
            floor = self_lid_confidence_floor(self.probe_seconds)
            return floor is not None and language_class(self.language) == 'supported' and confidence >= floor
        minimum = audio_lid_confidence_floor(self.probe_seconds) if self.evidence == 'audio_lid' else MIN_CONFIDENCE
        return language_class(self.language) == 'supported' and confidence >= minimum


def probe_wav(audio: bytes, *, sample_rate=16000, channels=1, encoding=None) -> tuple[bytes, float]:
    """At most 30 seconds leave this process, even for multi-hour recordings."""
    if encoding:
        if encoding not in {'linear16', 'pcm16', 'pcm_s16le'}:
            raise ValueError('unsupported probe encoding')
        if not 8000 <= sample_rate <= 48000 or channels not in (1, 2):
            raise ValueError('invalid probe format')
        frames = audio[: MAX_PROBE_SECONDS * sample_rate * channels * 2]
        rate, width, channel_count = sample_rate, 2, channels
    else:
        with wave.open(BytesIO(audio), 'rb') as source:
            rate, width, channel_count = source.getframerate(), source.getsampwidth(), source.getnchannels()
            if not 8000 <= rate <= 48000 or width != 2 or channel_count not in (1, 2):
                raise ValueError('invalid probe format')
            frames = source.readframes(MAX_PROBE_SECONDS * rate)
    if rate <= 0 or width != 2 or channel_count not in (1, 2) or not frames:
        raise ValueError('invalid probe audio')
    duration = len(frames) / (rate * width * channel_count)
    output = BytesIO()
    with wave.open(output, 'wb') as target:
        target.setparams((channel_count, width, rate, 0, 'NONE', 'not compressed'))
        target.writeframes(frames)
    return output.getvalue(), duration


def _probe_failure_outcome(exc: BaseException) -> str:
    if is_quota_error(exc):
        return 'quota'
    if isinstance(exc, httpx.TimeoutException):
        return 'timeout'
    if isinstance(exc, httpx.TransportError):
        return 'transport'
    if isinstance(exc, httpx.HTTPStatusError):
        status = getattr(getattr(exc, 'response', None), 'status_code', 0) or 0
        return 'http_5xx' if 500 <= status <= 599 else 'http_4xx'
    return 'error'


# Probe outcomes that mean the vendor itself was unusable (breaker, credits, transport, 5xx,
# 4xx such as 429, malformed answers), as opposed to our own refusal or missing configuration.
VENDOR_OUTAGE_OUTCOMES = frozenset(
    {'breaker_open', 'quota', 'timeout', 'transport', 'http_5xx', 'http_4xx', 'invalid_response', 'error'}
)
OUTAGE_FALLBACKS = Counter(
    'omi_batch_pipeline_language_outage_fallback_total',
    'Vendor LID unusable: self-LID verdict used, or none safe (stays und)',
    ['outcome'],
)


def detect(audio: bytes, *, before_probe=None, outcome_sink: list | None = None, **audio_options) -> LanguageDecision:
    """One cheap classification request; no client retries or content logging.

    ``outcome_sink`` receives the closed probe outcome, so a caller can tell a vendor outage
    from an uncertain answer without a second request.
    """
    decision, outcome = _detect(audio, before_probe=before_probe, **audio_options)
    if outcome_sink is not None:
        outcome_sink.append(outcome)
    return decision


def _detect(audio: bytes, *, before_probe=None, **audio_options) -> tuple[LanguageDecision, str]:
    outcome, seconds, sent = 'error', 0.0, False
    decision = LanguageDecision('und', 0.0, 'unavailable')
    try:
        try:
            body, seconds = probe_wav(audio, **audio_options)
        except ValueError:
            outcome = 'unsupported_format'
            return decision, outcome
        key = os.getenv('MODULATE_API_KEY', '')
        if not key:
            outcome = 'no_key'
            return decision, outcome
        if before_probe is not None and not before_probe():
            outcome = 'skipped'
            return decision, outcome
        if not breaker_allows(ENDPOINT_LID):
            outcome = 'breaker_open'
            return decision, outcome
        with httpx.Client(timeout=probe_timeout(httpx.Timeout(8, connect=2))) as client:
            sent = True
            record_vendor_payload('modulate', 'lid', len(body))
            response = client.post(
                LID_URL, headers={'X-API-Key': key}, files={'upload_file': ('language.wav', body, 'audio/wav')}
            )
        response.raise_for_status()
        record_breaker_success(ENDPOINT_LID)
        outcome = 'accepted'
        data = response.json()
        code = data.get('predicted_language_code')
        confidence = data.get('confidence')
        if (
            not isinstance(code, str)
            or len(code) != 2
            or not code.isascii()
            or not code.isalpha()
            or not _finite_number(confidence)
            or not 0 <= confidence <= 1
        ):
            outcome = 'invalid_response'
            note_provider_failure('modulate', PROVIDER_ERROR)
            return decision, outcome
        decision = LanguageDecision(code.lower(), float(confidence), 'audio_lid', seconds)
        return decision, outcome
    except Exception as e:
        outcome = _probe_failure_outcome(e)
        if outcome == 'quota':
            record_breaker_quota_error(ENDPOINT_LID)
        elif sent:
            record_breaker_other_failure(ENDPOINT_LID)
        # Observability only; the routing decision above is unchanged. A failed
        # probe is the degradation the sync empty-success guard needs to see.
        note_provider_failure('modulate', CREDIT_AUTH if outcome == 'quota' else PROVIDER_ERROR)
        return decision, outcome
    finally:
        try:
            PROBE_OUTCOMES.labels(outcome).inc()
        except Exception:
            pass
        if seconds and sent:
            try:
                PROBE_SECONDS.labels(outcome).inc(seconds)
            except Exception:
                pass
            record_vendor_burn(ENDPOINT_LID, 'ok' if outcome == 'accepted' else 'error', seconds)


def _self_gate(audio: bytes, surface: str, audio_options, *, before_probe=None) -> language_gate.SelfVerdict | None:
    """The shadow self-gate verdict for this audio, or None when shadow is off or unavailable."""
    if not language_gate_shadow_enabled():
        return None
    try:
        probe, probe_seconds = probe_wav(audio, **audio_options)
    except Exception:
        return None
    return _self_verdict(probe, probe_seconds, surface, before_probe=before_probe)


def _self_verdict(probe: bytes, probe_seconds: float, surface: str, *, before_probe=None):
    """One self-hosted classification of already-bounded probe audio, or None."""
    if before_probe is not None and not before_probe():
        return None
    verdict = language_gate.self_detect(probe, surface=surface)
    if verdict is not None:
        reported_seconds = verdict.audio_seconds
        # The model service's duration must describe the bounded bytes sent by
        # this process. Use our decoded measurement for the short-clip floor.
        if not _finite_number(reported_seconds) or abs(reported_seconds - probe_seconds) > 0.1:
            verdict = None
        else:
            verdict = replace(verdict, audio_seconds=probe_seconds)
    return verdict


def self_language_class(audio: bytes, *, before_probe=None) -> str:
    """The self gate's top-1 capability for one bounded window of speech, or 'unavailable'.

    A continuity check on speech after a vendor-admitted sample, never admission by itself. On
    prerecorded shadow (24 h, probes >= 10 s), the P(supported) floor refused 62% of probes the
    vendor called Parakeet-safe; the top-1 named an unsupported language on 3.6% of those and on
    ~85% of probes the vendor called an unsupported language.
    """
    try:
        probe, seconds = probe_wav(audio)
    except Exception:
        return 'unavailable'
    verdict = _self_verdict(probe, seconds, 'batch', before_probe=before_probe)
    return 'unavailable' if verdict is None else language_class(verdict.language)


def _outage_fallback(audio, surface, audio_options, verdict, *, before_probe=None) -> LanguageDecision | None:
    """The vendor probe is down: use the self-hosted gate's verdict under its own confidence floor.

    The smallest proven route (vroute-d, David 11-01: LID must survive a Modulate outage): the same
    model, floor and evidence as the shadow self gate, consulted only when the vendor answer
    is unusable. An unsafe or missing verdict keeps today's 'und' (held for recovery, never a guess).
    ``BATCH_VENDOR_FAILOVER_ENABLED=false`` restores vendor-only LID.
    """
    from config.batch_pipeline_vendor_failover import failover_enabled

    if not failover_enabled():
        return None
    if verdict is None:
        try:
            probe, probe_seconds = probe_wav(audio, **audio_options)
            verdict = _self_verdict(probe, probe_seconds, surface, before_probe=before_probe)
        except Exception:
            verdict = None
    decision = _self_decision(verdict) if verdict is not None else None
    safe = decision is not None and decision.parakeet_safe
    try:
        OUTAGE_FALLBACKS.labels('self_lid' if safe else 'unresolved').inc()
    except Exception:
        pass
    return decision if safe else None


def _self_decision(verdict: language_gate.SelfVerdict) -> LanguageDecision:
    return LanguageDecision(verdict.language, verdict.p_supported, 'self_lid', verdict.audio_seconds)


def compare_shadow_pair(audio: bytes, *, before_call, surface='batch_shadow') -> bool:
    """Compare identical bounded audio without consulting enforcement or selecting a route.

    Each call needs a fresh privacy/funding check. A caller must already hold a
    durable, at-most-once fleet probe reservation. No recognizer is invoked.
    """
    if not language_gate_shadow_enabled():
        return False
    probe, seconds = probe_wav(audio)
    if not before_call():
        return False
    verdict = language_gate.self_detect(probe, surface=surface)
    if verdict is not None:
        if not _finite_number(verdict.audio_seconds) or abs(verdict.audio_seconds - seconds) > 0.1:
            verdict = None
        else:
            verdict = replace(verdict, audio_seconds=seconds)
    vendor = detect(probe, before_probe=before_call)
    language_gate.record_shadow(surface, verdict, vendor)
    return verdict is not None and vendor.evidence == 'audio_lid' and vendor.confidence >= 0.9


# Share of skippable probes that still pay the vendor, so the shadow agreement series
# (omi_stt_language_gate_shadow_total) keeps measuring what the skip decides.
CONFIDENT_SKIP_AUDIT_PERCENT = 5


def _confident_skip_audited(audio: bytes) -> bool:
    digest = hashlib.sha256(audio).digest()
    return int.from_bytes(digest[:8], 'big') % 100 < CONFIDENT_SKIP_AUDIT_PERCENT


def _confident_skip_route(verdict: language_gate.SelfVerdict | None) -> str | None:
    """The route a confident shadow verdict decides on its own, or None to ask the vendor.

    Legacy sync segments only (resolve_file): the disagreement rate below was measured there, and
    sampled batch admission requires vendor audio_lid evidence. A self-parakeet verdict clears the
    self gate's confidence floor (prod shadow 24 h to 11-02 04:55Z: the vendor called 0.07% of them an
    unsupported language at >= 0.9). An unsupported top-1 can only move speech to the multilingual
    route. Anything in between keeps the vendor probe.
    """
    if verdict is None:
        return None
    mode = language_gate_confident_skip()
    if mode == 'off':
        return None
    if verdict.parakeet:
        return 'parakeet' if mode == 'both' else None
    return 'multilingual' if language_class(verdict.language) == 'unsupported' else None


def resolve_language(
    language,
    audio: bytes,
    *,
    before_probe=None,
    before_self_probe=None,
    surface='prerecorded',
    confident_skip=False,
    **audio_options,
) -> LanguageDecision:
    code = normalized_stt_language(language.strip() if isinstance(language, str) else None)
    if not would_probe(language):
        return LanguageDecision(code, 1.0, 'declared')
    verdict = (
        _self_gate(audio, surface, audio_options)
        if before_self_probe is None
        else _self_gate(audio, surface, audio_options, before_probe=before_self_probe)
    )
    skip = _confident_skip_route(verdict) if confident_skip and surface == 'prerecorded' else None
    if skip is not None and _confident_skip_audited(audio):
        language_gate.record_confident_skip(surface, 'audit')
        skip = None
    if skip is not None and verdict is not None:
        language_gate.record_confident_skip(surface, skip)
        decision = _self_decision(verdict)
    else:
        outcomes: list[str] = []
        decision = detect(audio, before_probe=before_probe, outcome_sink=outcomes, **audio_options)
        language_gate.record_shadow(surface, verdict, decision)
        if decision.evidence == 'unavailable' and bool(set(outcomes) & VENDOR_OUTAGE_OUTCOMES):
            fallback = _outage_fallback(audio, surface, audio_options, verdict, before_probe=before_self_probe)
            decision = fallback or decision
    record_decision(decision)
    return decision


def would_probe(language) -> bool:
    """Whether ``resolve_language`` classifies audio for this input language (else it is declared)."""
    return language_guard_enabled() and language_class(language) == 'unknown'


def record_decision(decision: LanguageDecision) -> None:
    """Count one routing decision; a reused conversation decision is counted exactly like a fresh one."""
    bounded = decision.language if decision.language in MODULATE_SUPPORTED_LANGUAGES else 'other'
    if decision.language == 'und':
        bounded = 'und'
    try:
        DETECTIONS.labels(bounded, 'parakeet' if decision.parakeet_safe else 'multilingual').inc()
        if not decision.parakeet_safe:
            from utils.observability.fallback import record_fallback

            record_fallback(
                component='stt_selection', from_mode='parakeet', to_mode='modulate', reason='other', outcome='degraded'
            )
    except Exception:
        pass


def select_decision(language, decision, selector):
    resolved = decision.language if decision.parakeet_safe else language
    selected = selector(resolved)
    from utils.batch_pipeline.language_metrics import record_route

    record_route('prerecorded', decision.language, 'parakeet' if selected[0] == 'parakeet' else 'multilingual')
    return selected


def speech_first_enabled(uid) -> bool:
    """The ``speech_first_lid`` reliability experiment for this owner (off without a uid or a rule)."""
    from config import reliability_experiments

    return reliability_experiments.enabled(reliability_experiments.SPEECH_FIRST_LID_FLAG_KEY, uid)


def speech_probe(wav: bytes, *, surface: str) -> tuple[bytes | None, float | None]:
    """(Packed strict-VAD speech as a probe WAV of at most MAX_PROBE_SECONDS, speech seconds).

    The probe is None when the unit has less than SPEECH_FLOOR_SECONDS of speech (silence for routing). Seconds is
    None when the scan cannot decide: audio that is not 16 kHz mono PCM16, or a unit longer than the scan window
    without speech in it. Callers then keep today's raw probe. A VAD failure raises; it is not silence.
    """
    from utils.stt.local_vad import offline_pcm_speech_segments

    with wave.open(BytesIO(wav), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
            SPEECH_PROBES.labels(surface, 'unscanned').inc()
            return None, None
        total = source.getnframes()
        pcm = source.readframes(SPEECH_SCAN_SECONDS * 16000)
    spans = offline_pcm_speech_segments(pcm) if len(pcm) >= 2 else []
    seconds = math.fsum(span['end'] - span['start'] for span in spans)
    if seconds < SPEECH_FLOOR_SECONDS:
        if total > SPEECH_SCAN_SECONDS * 16000:
            SPEECH_PROBES.labels(surface, 'unscanned').inc()
            return None, None
        SPEECH_PROBES.labels(surface, 'silent').inc()
        return None, seconds
    speech = b''.join(pcm[int(span['start'] * 16000) * 2 : int(span['end'] * 16000) * 2] for span in spans)
    output = BytesIO()
    with wave.open(output, 'wb') as target:
        target.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        target.writeframes(speech[: MAX_PROBE_SECONDS * 32000])
    SPEECH_PROBES.labels(surface, 'speech').inc()
    return output.getvalue(), seconds


def silent_decision(declared, seconds) -> 'LanguageDecision':
    """A unit with no speech to classify: Parakeet in the declared language when it serves it, without a probe."""
    language = normalized_stt_language(declared or '')
    if language_class(language) != 'supported':
        language = SILENT_UNIT_LANGUAGE
    return LanguageDecision(language, 1.0, 'no_speech', seconds)


async def speech_first_input(owner, declared, wav, strict_speech=None):
    """(probe audio, silent decision or None) for one batch unit under ``speech_first_lid``.

    ``strict_speech`` is the caller's own VAD verdict: True when ``wav`` is already packed speech (sampled path),
    False when the unit has none, None to scan here. A unit with under SPEECH_FLOOR_SECONDS of speech is decided
    silent without a probe. A declared language that is never probed, the rule off for the owner, or a scan that
    cannot decide: the audio unchanged and no decision. A VAD failure is not silence: it keeps today's raw probe.
    """
    from config import reliability_experiments
    from utils.executors import run_blocking, sync_executor

    if not would_probe(declared):
        return wav, None
    await reliability_experiments.warm(owner, reliability_experiments.SPEECH_FIRST_LID_FLAG_KEY)
    if not speech_first_enabled(owner):
        return wav, None
    if strict_speech is not None:
        seconds = packed_seconds(wav) if strict_speech else 0.0
        if seconds is None or seconds >= SPEECH_FLOOR_SECONDS:
            SPEECH_PROBES.labels('sampled', 'speech').inc()
            return wav, None
        SPEECH_PROBES.labels('sampled', 'silent').inc()
        return wav, silent_decision(declared, seconds)
    try:
        speech, seconds = await run_blocking(sync_executor, speech_probe, wav, surface='batch')
    except Exception:
        return wav, None
    if speech is None and seconds is not None:
        return wav, silent_decision(declared, seconds)
    return (wav if speech is None else speech), None


def packed_seconds(wav: bytes) -> float | None:
    """Length of an already packed speech WAV (its first window holds up to 30 s of speech); None if unreadable."""
    try:
        with wave.open(BytesIO(wav), 'rb') as source:
            return source.getnframes() / source.getframerate()
    except Exception:
        return None


def resolve_file(language, path, *, selector, before_probe=None, uid=None):
    """Return the final provider before a sync segment's dispatch/accounting.

    With ``speech_first_lid`` on for ``uid``, the probe is the file's strict-VAD speech, and a file with less than
    SPEECH_FLOOR_SECONDS of it goes to Parakeet with no probe (it has no language to detect)."""
    if not language_guard_enabled() or language_class(language) != 'unknown':
        return selector(language)
    try:
        with wave.open(str(path), 'rb') as source:
            body, _ = probe_wav_from_reader(source)
        if speech_first_enabled(uid):
            try:
                with open(path, 'rb') as file:
                    speech, seconds = speech_probe(file.read(), surface='prerecorded')
            except Exception:
                speech, seconds = None, None  # a VAD failure keeps today's raw probe
            if seconds is not None and speech is None:
                return select_decision(language, silent_decision(None, seconds), selector)
            if speech is not None:
                body = speech
        decision = resolve_language(language, body, before_probe=before_probe, confident_skip=True)
    except Exception:
        decision = LanguageDecision('und', 0.0, 'unavailable')
    return select_decision(language, decision, selector)


def probe_wav_from_reader(source):
    output = BytesIO()
    with wave.open(output, 'wb') as target:
        target.setparams(source.getparams())
        target.writeframes(source.readframes(MAX_PROBE_SECONDS * source.getframerate()))
    return output.getvalue(), 0


def resolve_url(language, url, *, selector):
    if not language_guard_enabled() or language_class(language) != 'unknown':
        return selector(language)
    try:
        chunks, size = [], 0
        with httpx.Client(timeout=httpx.Timeout(10, connect=2)) as client:
            with client.stream('GET', url) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes(chunk_size=65536):
                    remaining = MAX_DOWNLOAD_BYTES - size
                    chunks.append(chunk[:remaining])
                    size += min(len(chunk), remaining)
                    if size >= MAX_DOWNLOAD_BYTES:
                        break
        decision = resolve_language(language, b''.join(chunks))
    except Exception:
        decision = LanguageDecision('und', 0.0, 'unavailable')
    return select_decision(language, decision, selector)
