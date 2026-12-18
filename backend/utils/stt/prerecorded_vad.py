"""Local Silero VAD trimming for pre-recorded Modulate audio.

Modulate bills every uploaded second, silence included. For canonical 16 kHz mono
PCM16 WAV (the format fast-finish chunks and decoded sync uploads use) or FLAC of
the same shape, remove non-speech stretches using the same local strict-VAD union
and 250 ms context the batch provider stage uses, then map the returned word clock
back to the original timeline. Unsupported shapes, clips too short to benefit,
near-expired caller deadlines and VAD failures send the full audio unchanged.
"""

from __future__ import annotations

import io
import logging
import time
import wave
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from config.batch_pipeline_vendor_failover import vad_slicing_enabled
from utils.stt.prerecorded_deadline import verification_deadline

logger = logging.getLogger(__name__)

RATE = 16000
MIN_SECONDS = 5.0
MAX_SECONDS = 1200.0
MIN_DEADLINE_SECONDS = 2.0


@dataclass(frozen=True)
class ModulateSlice:
    audio: bytes
    original: tuple[Any, float, list[dict[str, Any]]]
    sliced: Any

    def restore(self, result: Any) -> Any:
        if isinstance(result, tuple) and len(result) == 2:
            words, language = result
            with_language = True
        else:
            words, language = result, None
            with_language = False
        if not isinstance(words, list) or not words:
            return result
        payload = {
            'words': [dict(word, timestamp=list(word['timestamp'])) for word in words],
            'diarization': {'turns': []},
        }
        self.sliced.restore(payload, self.original)
        restored = payload['words']
        return (restored, language) if with_language else restored


def _wrap_wav(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, 'wb') as writer:
        writer.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        writer.writeframes(pcm)
    return output.getvalue()


def _canonical_pcm(audio_bytes: bytes) -> Optional[Tuple[bytes, float]]:
    if not audio_bytes:
        return None
    if audio_bytes.startswith(b'fLaC'):
        try:
            import soundfile as sf

            info = sf.info(io.BytesIO(audio_bytes))
            if info.samplerate != RATE or info.channels != 1 or not MIN_SECONDS < info.duration <= MAX_SECONDS:
                return None
            data, rate = sf.read(io.BytesIO(audio_bytes), dtype='int16', always_2d=False)
            if rate != RATE or getattr(data, 'ndim', 1) != 1:
                return None
            pcm = data.astype('<i2', copy=False).tobytes()
        except Exception:
            return None
    else:
        try:
            with wave.open(io.BytesIO(audio_bytes), 'rb') as source:
                if (
                    source.getcomptype() != 'NONE'
                    or source.getnchannels() != 1
                    or source.getframerate() != RATE
                    or source.getsampwidth() != 2
                ):
                    return None
                frames = source.getnframes()
                duration = frames / RATE
                if not MIN_SECONDS < duration <= MAX_SECONDS:
                    return None
                pcm = source.readframes(frames)
        except (wave.Error, EOFError, OSError, ValueError):
            return None
        if len(pcm) != frames * 2:
            return None
    duration = len(pcm) / (RATE * 2)
    if not MIN_SECONDS < duration <= MAX_SECONDS:
        return None
    return pcm, duration


def _record_fallback() -> None:
    try:
        from utils.observability.fallback import record_fallback

        record_fallback(
            component='vad',
            from_mode='prerecorded_vendor_slice',
            to_mode='full_audio',
            reason='vad_failed',
            outcome='recovered',
        )
    except Exception:
        pass


def prepare_modulate_audio(audio_bytes: bytes) -> Optional[ModulateSlice]:
    """Return sliced WAV bytes and the timestamp restorer, or None for full audio."""
    if not vad_slicing_enabled():
        return None
    deadline = verification_deadline.get()
    if deadline is not None and deadline - time.monotonic() < MIN_DEADLINE_SECONDS:
        return None
    decoded = _canonical_pcm(audio_bytes)
    if decoded is None:
        return None
    pcm, duration = decoded
    try:
        from utils.stt import local_vad

        spans = local_vad.offline_pcm_speech_segments(pcm)
    except Exception as error:
        logger.warning('prerecorded_vad fallback exception_type=%s', type(error).__name__)
        _record_fallback()
        return None
    if not spans:
        return None
    try:
        from utils.batch_pipeline import vendor_vad

        _, sliced = vendor_vad.plan((pcm, duration, spans), active=True)
    except Exception as error:
        logger.warning('prerecorded_vad fallback exception_type=%s', type(error).__name__)
        _record_fallback()
        return None
    if sliced is None:
        return None
    compact_pcm = sliced.inspected[0]
    if not compact_pcm:
        return None
    return ModulateSlice(_wrap_wav(compact_pcm), (pcm, duration, spans), sliced)
