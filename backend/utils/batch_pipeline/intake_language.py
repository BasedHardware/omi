"""The audio that decides an uploaded unit's language: its speech, never a nearly silent start."""

import io
import wave

from config.batch_language_recovery import SPEECH_FLOOR_SECONDS, inherited_language
from config.batch_pipeline import language_inheritance_enabled
from config.prerecorded_language import language_class
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline.language_decision_reuse import ConversationLanguageMemo
from utils.executors import run_blocking, sync_executor
from utils.observability.fallback import record_fallback
from utils.stt import batch_language, local_vad

SAMPLE_SCAN_SECONDS = 600  # a sampled upload is held and classified whole up to this much audio; larger stays legacy


def _speech_pcm(pcm, spans) -> bytes:
    return b''.join(pcm[int(span['start'] * 16000) * 2 : int(span['end'] * 16000) * 2] for span in spans)


def pack_speech_windows(pcm, spans):
    speech = _speech_pcm(pcm, spans)
    if not speech:
        return None
    step = 30 * 32000
    return [
        audio_unit(0, speech[start : start + step]).wav
        for start in [0, *(min(start, len(speech) - step) for start in range(step, len(speech), step))]
    ]


def leading_speech(wav: bytes) -> bytes:
    """The first 30 s of strict-VAD speech, read a minute at a time and only as far as SAMPLE_SCAN_SECONDS."""
    speech = b''
    with wave.open(io.BytesIO(wav), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
            raise ValueError('speech sample requires 16kHz mono PCM16')
        for _ in range(0, SAMPLE_SCAN_SECONDS, 60):
            pcm = source.readframes(60 * 16000)
            if not pcm or len(speech) >= 30 * 32000:
                break
            speech += _speech_pcm(pcm, local_vad.offline_pcm_speech_segments(pcm))
    return speech[: 30 * 32000]


async def classify_unsampled_unit(classify, memo, store, item, input_language, wav, target, user):
    """A unit's LID decision from its speech, like a sampled upload's: a quiet start alone reads as ja or nb.

    With too little speech to name a language the person's own one is used. Without one the whole unit is
    probed, and that answer never decides the rest of the conversation. While the vendor's LID is down the
    whole unit is asked as well: the worker takes a self-hosted answer only about the unit's own first 30 s.
    """
    whole, unremembered = wav, ConversationLanguageMemo(store, item.owner_id, None, input_language)
    if batch_language.would_probe(input_language):
        if (reused := await memo.reusable()) is not None:
            return reused
        try:
            speech = await run_blocking(sync_executor, leading_speech, wav)
        except Exception:
            record_fallback(
                component='sync_dispatch',
                from_mode='strict_vad',
                to_mode='whole_unit_probe',
                reason='vad_failed',
                outcome='degraded',
            )
        else:
            if len(speech) >= SPEECH_FLOOR_SECONDS * 32000:
                wav = audio_unit(0, speech).wav
            else:
                memo = unremembered
                own = language_inheritance_enabled() and inherited_language(
                    target.get('language'), user.get('language')
                )
                if own and language_class(own) == 'supported' and item.duration_seconds <= SAMPLE_SCAN_SECONDS:
                    return batch_language.LanguageDecision(own, 1.0, 'declared')
    decision, _ = await classify(memo, store, item, input_language, wav)
    if wav is not whole and decision.evidence != 'audio_lid':
        decision, _ = await classify(unremembered, store, item, input_language, whole)
        if not decision.parakeet_safe:  # a vendor back by now may have named the quiet start
            decision = batch_language.LanguageDecision('und', 0.0, 'unavailable')
    return decision
