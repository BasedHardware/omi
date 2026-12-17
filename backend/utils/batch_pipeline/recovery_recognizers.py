"""Validated single-call recognizers for fenced CPU batch recovery."""

import io
import wave

from config.batch_pipeline import empty_asr_disposition_enabled
from config.policy import RecoveryPolicy
from config.prerecorded_stt import missing_provider_environment
from config.stt_provider_policy import provider_is_enabled, STTServingSurface
from utils.executors import run_blocking, sync_executor
from utils.batch_pipeline.contracts import projection_speech_spans, worker_vad_word_spans
from utils.batch_pipeline.recovery_disposition import (
    inspect_audio,
    silence_payload,
    at_stage,
    stage_failure,
    RecoveryFailure,
    RecoveryProviderFailed,
    MultilingualEmpty,
    WordsWithoutVad,
    result_outcome,
)

MODULATE_SAFE_UPLOAD_BYTES = 95 * 1024 * 1024


def recognizer_attempt(operation):
    """A validated word response with no VAD remains billable, never silence."""
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from database.batch_pipeline_projection_protocol import ProjectionBlocked

    try:
        payload = operation()
        result_outcome(payload)
        return payload, 'words', len(payload['words'])
    except (BatchPrivacyBlocked, ProjectionBlocked):
        raise
    except MultilingualEmpty:
        return None, 'empty', 0
    except WordsWithoutVad as error:
        return None, 'words', error.word_count
    except Exception:
        return None, 'error', None


def independent_ready():
    return provider_is_enabled('soniox', STTServingSurface.HELD_RECOVERY) and not missing_provider_environment('soniox')


def transcribe(item, binding, audio, *, multilingual=None, force_recognition=False, worker_speech=None):
    """Use the sync client directly, with no whole-upload coordinator or retries."""
    # Preserve the existing deferred STT boundary: its transitive encryption
    # module requires runtime secrets and cannot join credential-free imports.
    from utils.stt.modulate_batch import single_language_hint_for_user
    from utils.stt.pre_recorded import prerecorded_from_bytes, modulate_prerecorded_from_bytes
    from utils.stt.parakeet_request_metrics import parakeet_caller

    pcm, duration, spans = inspect_audio(item, audio)
    if not spans and not force_recognition:
        if empty_asr_disposition_enabled():
            return silence_payload(duration)
        raise RecoveryFailure('strict_vad', 'no_speech')
    # attempts=2 disables all existing client retry branches. An uncertain call
    # must remain held, never be silently reissued by the recovery dispatcher.
    use_multilingual = RecoveryPolicy().speech_empty_multilingual if multilingual is None else multilingual
    try:
        output = recovery_audio(pcm) if use_multilingual else canonical_wav(pcm)
    except Exception:
        if not use_multilingual:
            raise
        raise RecoveryProviderFailed(duration, spans, worker_speech) from None
    hint = single_language_hint_for_user(binding.owner_id, binding.language, component='stt_prerecorded')
    if use_multilingual:
        # Unknown intake language currently selects Parakeet again. Its European
        # language model cannot recover unsupported-language speech by repadding.
        # Use an independent multilingual provider within the SAME paid intent;
        # attempts=2 disables Modulate's recursive retry branches too.
        if hint is not None:
            dispatch = lambda: modulate_prerecorded_from_bytes(
                output, language=binding.language, return_language=True, attempts=2, language_hint=hint
            )
        else:
            dispatch = lambda: modulate_prerecorded_from_bytes(
                output, language=binding.language, return_language=True, attempts=2
            )
    else:
        if hint is not None:
            dispatch = lambda: prerecorded_from_bytes(
                output, language=binding.language, return_language=True, attempts=2, language_hint=hint
            )
        else:
            dispatch = lambda: prerecorded_from_bytes(
                output, language=binding.language, return_language=True, attempts=2
            )
    with parakeet_caller('batch_recovery'):
        try:
            response = at_stage('provider', 'provider_failed', dispatch)
        except RecoveryFailure as error:
            if error.reason != 'provider_failed':
                raise
            raise RecoveryProviderFailed(duration, spans, worker_speech) from None
    words, language = at_stage(
        'response_validation',
        'invalid_response',
        lambda: validate_response(response, duration, spans, multilingual=use_multilingual),
    )
    return words_payload(duration, spans, words, language, worker_speech=worker_speech)


def second_transcribe(item, audio, empty, second_chance=False, takeover_max_seconds=None):
    """One independent Soniox async call after Modulate's validated empty response."""
    from utils.stt.soniox_batch import transcribe as soniox_transcribe

    # Reuse the first call's strict VAD instead of running it again.
    output, duration, spans = independent_audio(item, audio, empty)
    # Only an operator take-over carries its sealed plan bound to the Soniox gate.
    scoped = {'takeover_max_seconds': takeover_max_seconds} if takeover_max_seconds is not None else {}
    response = at_stage(
        'provider',
        'provider_failed',
        lambda: soniox_transcribe(output, duration, second_chance=second_chance, **scoped),
    )
    return independent_payload(response, duration, spans, getattr(empty, 'worker_speech', None))


def independent_audio(item, audio, empty):
    pcm, duration, spans = inspect_audio(item, audio, vad=lambda _: empty.spans)
    return canonical_wav(pcm), duration, spans


def independent_payload(response, duration, spans, worker_speech=None):
    words, language = at_stage(
        'response_validation',
        'invalid_response',
        lambda: validate_response(response, duration, spans, multilingual=True),
    )
    return {**words_payload(duration, spans, words, language, worker_speech=worker_speech), 'words_provider': 'soniox'}


async def second_transcribe_async(item, audio, empty, second_chance=False):
    from utils.stt.soniox_batch import transcribe_async as soniox_transcribe_async

    output, duration, spans = await run_blocking(sync_executor, independent_audio, item, audio, empty)
    try:
        response = await soniox_transcribe_async(output, duration, second_chance=second_chance)
    except Exception as error:
        raise stage_failure('provider', 'provider_failed', error) from None
    return await run_blocking(
        sync_executor, independent_payload, response, duration, spans, getattr(empty, 'worker_speech', None)
    )


def canonical_wav(pcm):
    # Keep the authenticated intake manifest in the original artifact only;
    # third-party STT receives canonical audio without ancillary provenance.
    output = io.BytesIO()
    with wave.open(output, 'wb') as clean:
        clean.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        clean.writeframes(pcm)
    return output.getvalue()


def recovery_audio(pcm):
    """Keep small WAVs unchanged; losslessly compress large units before one POST.

    Modulate accepts FLAC (https://platform.modulate.ai/pricing). Check the
    encoded size too: noisy PCM may not compress enough. That refusal follows
    the same guarded independent-provider path as a failed Modulate call.
    """
    # canonical_wav adds a 44-byte PCM header. Avoid allocating a second full
    # uncompressed copy for large units while encoding FLAC.
    if len(pcm) + 44 <= MODULATE_SAFE_UPLOAD_BYTES:
        return canonical_wav(pcm)
    import numpy as np
    import soundfile as sf

    compressed = io.BytesIO()
    sf.write(compressed, np.frombuffer(pcm, dtype='<i2'), 16000, format='FLAC', subtype='PCM_16')
    encoded = compressed.getvalue()
    if len(encoded) > MODULATE_SAFE_UPLOAD_BYTES:
        raise RecoveryFailure('provider', 'provider_failed')
    return encoded


def validate_response(response, duration, spans, *, multilingual):
    from utils.batch_pipeline.word_validation import validate_words

    if not isinstance(response, tuple) or len(response) != 2:
        raise ValueError('response shape')
    raw, language = response
    if not isinstance(language, str) or not language:
        raise ValueError('response language')
    words = validate_words([{**word, 'word': word['text']} for word in raw], duration)
    if not words:
        if multilingual:
            raise MultilingualEmpty(duration, spans)
        raise RecoveryFailure('response_validation', 'empty_asr')
    return words, language


def words_payload(duration, spans, words, language, *, worker_speech=None):
    evidence = None
    if not spans and worker_speech:
        # Strict CPU VAD can miss short low-energy speech that the GPU worker's
        # bound VAD receipt measured. Words alone never prove speech: only with
        # that independent measurement may their clocks place it, and
        # speech_seconds stays the acoustic measure (lead ruling ef03d2).
        spans = worker_vad_word_spans(words, duration, worker_speech)
        evidence = {'speech_spans_source': 'worker_vad_word_clocks', 'worker_vad_speech_seconds': worker_speech}
    if not spans:
        raise WordsWithoutVad(len(words))
    # Preserve legacy speaker labels directly in build_incoming. Exclusive batch
    # diarization turns cannot represent overlapping legacy utterances.
    payload = {
        'audio_seconds': duration,
        'speech_seconds': sum(s['end'] - s['start'] for s in spans),
        'speech_spans': spans,
        'words': words,
        'diarization': {'turns': []},
        'words_provider': 'legacy_sync',
        'language': language,
        'recovery_version': 1,
        **(evidence or {}),
    }
    at_stage('payload_validation', 'invalid_payload', lambda: projection_speech_spans(payload, duration))
    return payload
