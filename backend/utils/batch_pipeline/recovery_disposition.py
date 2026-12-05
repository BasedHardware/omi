"""Content-free recovery failures and strict, in-memory silence evidence."""

import io
import logging
import wave
from collections.abc import Callable
from typing import Any

from config.batch_pipeline_empty_asr import terminal_empty_allowed

from utils.observability.reasons import (
    ReasonFamily,
    RecoveryFailureReason,
    RecoveryFailureStage,
    reason_label,
    reason_values,
)

STAGES = reason_values(RecoveryFailureStage)
REASONS = reason_values(RecoveryFailureReason)
AUDIO_DURATION_TOLERANCE_SECONDS = 0.1
logger = logging.getLogger(__name__)


def log_result_held(route, stage, *, exception_type='none', reason='exception'):
    """Content-free diagnostics; logging must not chain a private exception."""
    try:
        logger.warning(
            'event=batch_recovery_result_held route=%s stage=%s reason=%s exception_type=%s',
            route,
            stage,
            reason,
            exception_type,
        )
    except Exception:
        pass


class RecoveryFailure(ValueError):
    def __init__(self, stage: str, reason: str):
        self.stage = stage if stage in STAGES else 'provider'
        # Behaviour-neutral: unknown folds to operation_failed as before; the miss is also counted.
        self.reason = reason if reason in REASONS else 'operation_failed'
        reason_label(ReasonFamily.RECOVERY_FAILURE, reason, RecoveryFailureReason)
        super().__init__(self.reason)


def stage_failure(stage: str, reason: str, error: Exception) -> RecoveryFailure:
    """Build the same bounded failure even when diagnostic logging fails."""
    failure = RecoveryFailure(stage, reason)
    try:
        logger.warning(
            'event=batch_recovery_stage_failure stage=%s reason=%s exception_type=%s',
            failure.stage,
            failure.reason,
            type(error).__name__,
        )
    except Exception:
        pass
    return failure


def at_stage(stage: str, reason: str, operation: Callable[[], Any]):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    try:
        return operation()
    except (RecoveryFailure, BatchPrivacyBlocked):
        raise
    except Exception as error:
        raise stage_failure(stage, reason, error) from None


def inspect_audio(item, audio, *, vad=None):
    """Return canonical PCM and validated strict VAD; failures never mean silence."""

    def decode():
        with wave.open(io.BytesIO(audio), 'rb') as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
                raise ValueError('shape')
            duration = wav.getnframes() / 16000
            if not 0 < duration <= 7200 or abs(duration - item.duration_seconds) > AUDIO_DURATION_TOLERANCE_SECONDS:
                raise ValueError('duration')
            pcm = wav.readframes(wav.getnframes())
            if len(pcm) != wav.getnframes() * 2:
                raise ValueError('truncated')
            return pcm, duration

    pcm, duration = at_stage('audio_validation', 'invalid_audio', decode)
    if vad is None:
        from utils.stt.local_vad import offline_pcm_speech_segments

        vad = offline_pcm_speech_segments
    raw = at_stage('strict_vad', 'vad_failed', lambda: vad(pcm))

    def validate():
        from utils.batch_pipeline.contracts import projection_speech_spans

        if not isinstance(raw, list):
            raise ValueError('VAD result')
        spans = [{'start': s['start'], 'end': s['end']} for s in raw]
        if spans:
            projection_speech_spans(
                {'speech_spans': spans, 'speech_seconds': sum(s['end'] - s['start'] for s in spans)}, duration
            )
        return spans

    spans = at_stage('strict_vad', 'invalid_vad', validate)
    return pcm, duration, spans


def silence_payload(duration):
    return {
        'audio_seconds': duration,
        'speech_seconds': 0.0,
        'speech_spans': [],
        'words': [],
        'diarization': {'turns': [], 'outcome': 'silence'},
        'words_provider': 'strict_local_vad',
        'recovery_version': 1,
        'outcome': 'silence',
    }


def result_outcome(payload):
    """Silence requires strict-VAD evidence, including any independent subframe verdict."""
    outcome = payload.get('outcome', 'success')
    if outcome == 'silence':
        independent = payload.get('words_provider') == 'independent_empty_strict_vad'
        if (
            payload.get('words') != []
            or payload.get('speech_spans') != []
            or payload.get('speech_seconds') != 0
            or (payload.get('words_provider') != 'strict_local_vad' and not independent)
        ):
            raise RecoveryFailure('payload_validation', 'invalid_payload')
        if independent:
            at_stage('payload_validation', 'invalid_payload', lambda: validate_independent_silence(payload))
    elif outcome == 'no_recoverable_speech':
        from utils.batch_pipeline.contracts import projection_speech_spans

        from config.batch_language_recovery import below_speech_floor

        floor = payload.get('words_provider') == SPEECH_FLOOR_PROVIDER
        if floor and (
            payload.get('recognition_evidence') != SPEECH_FLOOR_EVIDENCE
            or not below_speech_floor(payload.get('speech_seconds'))
        ):
            raise RecoveryFailure('payload_validation', 'invalid_payload')
        if payload.get('words') != [] or (
            not floor
            and (
                payload.get('words_provider') != 'exhausted_recognizers'
                or payload.get('recognition_evidence')
                not in (
                    EMPTY_EVIDENCE,
                    TWO_PROVIDER_EMPTY_EVIDENCE,
                    LANGUAGE_GUARD_EMPTY_EVIDENCE,
                    SECOND_CHANCE_EMPTY_EVIDENCE,
                )
                or (
                    payload.get('recognition_evidence') == SECOND_CHANCE_EMPTY_EVIDENCE
                    and payload.get('recognizer_receipts')
                    != {
                        provider: {
                            'provider': provider,
                            'outcome': 'empty',
                            'word_count': 0,
                            'vad_speech_seconds': payload.get('speech_seconds'),
                        }
                        for provider in ('modulate', 'soniox')
                    }
                )
            )
        ):
            raise RecoveryFailure('payload_validation', 'invalid_payload')
        at_stage(
            'payload_validation', 'invalid_payload', lambda: projection_speech_spans(payload, payload['audio_seconds'])
        )
    elif outcome != 'success':
        raise RecoveryFailure('payload_validation', 'invalid_payload')
    return outcome


def validate_independent_silence(payload):
    from config.batch_language_recovery import below_silence_threshold
    from utils.batch_pipeline.contracts import projection_speech_spans, validate_measured_vad

    seconds = validate_measured_vad(payload.get('measured_vad_speech_seconds'), payload['audio_seconds'])
    if seconds is None or not below_silence_threshold(seconds):
        raise ValueError('independent silence VAD bound')
    spans = payload.get('measured_vad_speech_spans')
    if seconds:
        projection_speech_spans({'speech_spans': spans, 'speech_seconds': seconds}, payload['audio_seconds'])
    elif spans != []:
        raise ValueError('independent silence VAD shape')
    if payload.get('recognizer_receipts') != {
        provider: {'provider': provider, 'outcome': 'empty', 'word_count': 0, 'vad_speech_seconds': seconds}
        for provider in ('modulate', 'soniox')
    }:
        raise ValueError('two independent empty receipts required')


def result_vad_evidence(payload):
    """Measurement from a validated result, including deterministic saved-result replay."""
    outcome = result_outcome(payload)
    if outcome == 'silence':
        return payload.get('measured_vad_speech_seconds', 0.0)
    return payload.get('speech_seconds')


SPEECH_FLOOR_PROVIDER = 'strict_vad_speech_floor'
SPEECH_FLOOR_EVIDENCE = {'strict_vad_speech': 'below_floor'}


def speech_floor_payload(duration, spans):
    """A unit with less strict-VAD speech than the floor closes without a vendor call (speech_first_lid).

    It projects as silence does; the evidence and provider name the floor, not a recognizer."""
    payload = {
        'audio_seconds': duration,
        'speech_seconds': sum(s['end'] - s['start'] for s in spans),
        'speech_spans': spans,
        'words': [],
        'diarization': {'turns': [], 'outcome': 'no_recoverable_speech'},
        'words_provider': SPEECH_FLOOR_PROVIDER,
        'recovery_version': 1,
        'outcome': 'no_recoverable_speech',
        'recognition_evidence': dict(SPEECH_FLOOR_EVIDENCE),
    }
    result_outcome(payload)
    return payload


def independent_silence_payload(duration, spans):
    seconds = sum(s['end'] - s['start'] for s in spans)
    payload = {
        **silence_payload(duration),
        'words_provider': 'independent_empty_strict_vad',
        'measured_vad_speech_seconds': seconds,
        'measured_vad_speech_spans': spans,
        'recognizer_receipts': {
            provider: {'provider': provider, 'outcome': 'empty', 'word_count': 0, 'vad_speech_seconds': seconds}
            for provider in ('modulate', 'soniox')
        },
    }
    result_outcome(payload)
    return payload


EMPTY_EVIDENCE = {'gpu_padded_retry': 'empty', 'multilingual_recovery': 'empty'}
# The worker skipped the padded retry for long unknown-language speech, so two
# independent multilingual recognizers stand in for it.
TWO_PROVIDER_EMPTY_EVIDENCE = {
    'gpu_padded_retry': 'skipped_long_speech',
    'multilingual_recovery': 'empty',
    'second_multilingual_recovery': 'empty',
}
# No fabricated GPU retry evidence for validation/short/oversize holds. Both
# valid-empty recognizer receipts accompany this shape in the result artifact.
SECOND_CHANCE_EMPTY_EVIDENCE = {
    'multilingual_recovery': 'empty',
    'second_multilingual_recovery': 'empty',
}
LANGUAGE_GUARD_EMPTY_EVIDENCE = {
    'gpu_language_guard': 'unsupported_language',
    'multilingual_recovery': 'empty',
    'second_multilingual_recovery': 'empty',
}


class MultilingualEmpty(RecoveryFailure):
    """Affirmative positive VAD and a validated empty multilingual response, no content."""

    def __init__(self, duration, spans, worker_speech=None):
        super().__init__('response_validation', 'empty_asr')
        self.duration, self.spans = duration, spans
        # Bound worker VAD seconds the independent recognizer may cite (see words_payload).
        self.worker_speech = worker_speech


class RecoveryProviderFailed(RecoveryFailure):
    """Provider failure with validated audio/VAD context for guarded failover."""

    def __init__(self, duration, spans, worker_speech=None):
        super().__init__('provider', 'provider_failed')
        self.duration, self.spans, self.worker_speech = duration, spans, worker_speech


class WordsWithoutVad(RecoveryFailure):
    """Recognized words contradict zero VAD; retain both facts instead of silence."""

    def __init__(self, word_count):
        super().__init__('payload_validation', 'invalid_payload')
        self.word_count = word_count


def padded_empty(job):
    return job.get('worker_empty_evidence') == {'padded_retry': 'empty', 'version': 1}


def padded_skipped(job):
    return job.get('worker_empty_evidence') in (
        {'padded_retry': 'skipped_oversize', 'version': 1},
        {'padded_retry': 'skipped_long_speech', 'version': 1},
    )


def padded_long_speech(job):
    return job.get('worker_empty_evidence') == {'padded_retry': 'skipped_long_speech', 'version': 1}


def terminal_empty_payload(
    duration, spans, evidence=EMPTY_EVIDENCE, *, recognizer_receipts=None, language_guarded=False
):
    if not terminal_empty_allowed(spans, recognizer_receipts=recognizer_receipts, language_guarded=language_guarded):
        raise MultilingualEmpty(duration, spans)
    payload = {
        'audio_seconds': duration,
        'speech_seconds': sum(s['end'] - s['start'] for s in spans),
        'speech_spans': spans,
        'words': [],
        'diarization': {'turns': [], 'outcome': 'no_recoverable_speech'},
        'words_provider': 'exhausted_recognizers',
        'recovery_version': 1,
        'outcome': 'no_recoverable_speech',
        'recognition_evidence': dict(evidence),
        **({'recognizer_receipts': recognizer_receipts} if recognizer_receipts is not None else {}),
    }
    result_outcome(payload)
    return payload
