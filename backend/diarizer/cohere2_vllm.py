"""One loopback request per VAD window. Preserve input order and per-window failures."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import logging
import math
import os
from typing import NoReturn
import unicodedata
import wave
import zlib

import httpx
import numpy as np

from utils.batch_pipeline.cohere_text import alignment_text
from utils.batch_pipeline.word_validation import BatchValidationError, ValidationReason, validate_words
from utils.observability.fallback import record_fallback

ENDPOINT = 'http://127.0.0.1:8000/v1/audio/transcriptions'
# Cohere 2B encoder subsampling stride (80 ms). vLLM's CTC aligner reports
# frame-quantized end times without capping to exact sample duration.
FRAME_DURATION_SECONDS = 0.08
# Conservative warmer-temperature retry ladder only for runaway loops or
# unaligned non-empty decodes (never for clean empty windows).
RETRY_TEMPERATURES = ('0', '0.2', '0.4', '0.6', '0.8')
_COMPRESSION_MIN_BYTES = 160
_COMPRESSION_RATIO_LIMIT = 2.8
_EXTREME_COMPRESSION_MIN_BYTES = 240
_EXTREME_COMPRESSION_RATIO_LIMIT = 6.5
_RUNAWAY_LETTERS_PER_SECOND = 18.0
_CHAR_NGRAM_MAX_SIZE = 24
_CHAR_NGRAM_MIN_REPEATS = 6
_CHAR_NGRAM_MIN_SPAN = 24
_CHAR_NGRAM_ALIGNED_MIN_SPAN = 36
_CHAR_NGRAM_ALIGNED_MIN_FRACTION = 0.4
_WORD_NGRAM_MAX_SIZE = 8
_WORD_NGRAM_ALIGNED_MIN_SPAN = 14
_WORD_NGRAM_ALIGNED_MIN_FRACTION = 0.4
_STRAY_PUNCTUATION_MAX_CHARS = 8

logger = logging.getLogger(__name__)


class _RetryableWindowError(BatchValidationError):
    """A greedy decode loop or unaligned non-empty decode worth retrying warmer."""


def _letters(text: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKC', text) if c.isalnum())


def _compression_ratio(text: str) -> float:
    raw = text.encode('utf-8')
    if not raw:
        return 0.0
    return len(raw) / max(1, len(zlib.compress(raw)))


def _has_repeated_char_ngram(text: str, *, aligned: bool = False) -> bool:
    compact = ''.join(unicodedata.normalize('NFKC', text).split())
    n = len(compact)
    if n < _CHAR_NGRAM_MIN_SPAN:
        return False
    max_size = min(_CHAR_NGRAM_MAX_SIZE, n // _CHAR_NGRAM_MIN_REPEATS)
    for size in range(1, max_size + 1):
        index = 0
        limit = n - size * _CHAR_NGRAM_MIN_REPEATS + 1
        while index < limit:
            piece = compact[index : index + size]
            repeats = 1
            pos = index + size
            while pos + size <= n and compact[pos : pos + size] == piece:
                repeats += 1
                pos += size
            span = repeats * size
            if repeats >= _CHAR_NGRAM_MIN_REPEATS and span >= _CHAR_NGRAM_MIN_SPAN:
                if not aligned or span >= _CHAR_NGRAM_ALIGNED_MIN_SPAN or span >= n * _CHAR_NGRAM_ALIGNED_MIN_FRACTION:
                    return True
            index = pos if repeats > 1 else index + 1
    return False


def _has_repeated_word_ngram(text: str, *, aligned: bool = False) -> bool:
    tokens = unicodedata.normalize('NFKC', text).lower().split()
    n = len(tokens)
    if n < 8:
        return False
    max_size = min(_WORD_NGRAM_MAX_SIZE, n // 6)
    for size in range(1, max_size + 1):
        min_repeats = 8 if size == 1 else 6
        index = 0
        limit = n - size * min_repeats + 1
        while index < limit:
            piece = tokens[index : index + size]
            repeats = 1
            pos = index + size
            while pos + size <= n and tokens[pos : pos + size] == piece:
                repeats += 1
                pos += size
            if repeats >= min_repeats:
                span = repeats * size
                if not aligned or span >= _WORD_NGRAM_ALIGNED_MIN_SPAN or span >= n * _WORD_NGRAM_ALIGNED_MIN_FRACTION:
                    return True
            index = pos if repeats > 1 else index + 1
    return False


def repetition_loop_kind(text: str, *, aligned: bool = False, duration: float | None = None) -> str | None:
    """Detect runaway decoder repetition loops without rejecting normal speech.

    Punctuation loops and unaligned/partially-aligned n-gram loops are rejected
    strictly. When CTC fully aligns every spoken character in the window, brief
    natural human repetitions (e.g. backchannels inside a long window) pass
    unless the repeated span dominates the window, exceeds the aligned runaway
    span cap, or hits extreme compression / impossible speaking rate.
    """
    stripped = text.strip()
    if not stripped:
        return None
    letters = _letters(stripped)
    if not letters and len(stripped) > _STRAY_PUNCTUATION_MAX_CHARS:
        return 'punctuation_loop'
    if _has_repeated_char_ngram(stripped, aligned=aligned) or _has_repeated_word_ngram(stripped, aligned=aligned):
        return 'ngram_loop'
    raw_len = len(stripped.encode('utf-8'))
    if raw_len >= _COMPRESSION_MIN_BYTES:
        ratio = _compression_ratio(stripped)
        if ratio > _COMPRESSION_RATIO_LIMIT:
            extreme = raw_len >= _EXTREME_COMPRESSION_MIN_BYTES and ratio > _EXTREME_COMPRESSION_RATIO_LIMIT
            runaway_rate = duration is not None and len(letters) / max(duration, 1.0) > _RUNAWAY_LETTERS_PER_SECOND
            if not aligned or extreme or runaway_rate:
                return 'compression_loop'
    return None


def _reject(reason: ValidationReason, check: str, *, retryable: bool = False, **fields: object) -> NoReturn:
    detail = ' '.join(f'{key}={value}' for key, value in fields.items())
    logger.warning('event=cohere2_timed_words_rejected reason=%s check=%s %s', reason.value, check, detail)
    error_cls = _RetryableWindowError if retryable else BatchValidationError
    raise error_cls(reason)


def timed_words(response, duration):
    if not isinstance(response, dict) or 'text' not in response or 'words' not in response:
        _reject(ValidationReason.WORD_SHAPE, 'response_shape', response_type=type(response).__name__)
    text = response['text']
    rows = response['words']
    if not isinstance(text, str) or not isinstance(rows, list):
        _reject(
            ValidationReason.WORD_SHAPE,
            'response_shape',
            text_type=type(text).__name__,
            rows_type=type(rows).__name__,
        )
    stripped = text.strip()
    if not stripped:
        if rows:
            _reject(ValidationReason.WORD_SHAPE, 'response_shape', text_chars=0, word_count=len(rows))
        # Empty ASR for one window is valid; chunk-level assembly fails only if every window is empty.
        return []
    expected_letters = _letters(stripped)
    aligned_row_letters = _letters(
        ''.join(r['word'] for r in rows if isinstance(r, dict) and isinstance(r.get('word'), str))
    )
    fully_aligned = bool(rows) and aligned_row_letters == expected_letters
    loop_kind = repetition_loop_kind(stripped, aligned=fully_aligned, duration=duration)
    if loop_kind is not None:
        _reject(
            ValidationReason.WORD_CLOCK,
            'repetition_loop',
            retryable=True,
            loop=loop_kind,
            text_chars=len(stripped),
            text_letters=len(expected_letters),
            word_count=len(rows),
            comp=f'{_compression_ratio(stripped):.2f}',
            duration=f'{duration:.3f}',
        )
    if not rows:
        if not expected_letters and len(stripped) <= _STRAY_PUNCTUATION_MAX_CHARS:
            return []
        _reject(
            ValidationReason.WORD_CLOCK,
            'unaligned_text',
            retryable=True,
            text_chars=len(stripped),
            text_letters=len(expected_letters),
            comp=f'{_compression_ratio(stripped):.2f}',
            duration=f'{duration:.3f}',
        )
    parsed = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or 'word' not in row or 'start' not in row or 'end' not in row:
            _reject(ValidationReason.WORD_SHAPE, 'response_shape', index=index, word_count=len(rows))
        try:
            start, end = float(row['start']), float(row['end'])
        except (TypeError, ValueError):
            _reject(ValidationReason.WORD_SHAPE, 'response_shape', index=index, word_count=len(rows))
        # Clamp single-frame (80 ms) CTC quantization overshoot at the audio tail.
        if (
            math.isfinite(start)
            and math.isfinite(end)
            and 0.0 <= start < duration < end <= duration + FRAME_DURATION_SECONDS
        ):
            end = duration
        parsed.append({'word': row['word'], 'timestamp': [start, end]})
    try:
        words = validate_words(parsed, duration)
    except BatchValidationError as error:
        starts = [w['timestamp'][0] for w in parsed if math.isfinite(w['timestamp'][0])]
        ends = [w['timestamp'][1] for w in parsed if math.isfinite(w['timestamp'][1])]
        logger.warning(
            'event=cohere2_timed_words_rejected reason=%s check=validate_words word_count=%d '
            'min_start=%s max_end=%s duration=%.3f',
            error.reason,
            len(rows),
            f'{min(starts):.3f}' if starts else 'none',
            f'{max(ends):.3f}' if ends else 'none',
            duration,
        )
        raise
    previous_end = 0.0
    for index, word in enumerate(words):
        start, end = word['timestamp']
        if start < previous_end:
            # Clamp single-frame (80 ms) CTC overshoot across internal vLLM chunk seams.
            if (
                index > 0
                and previous_end - start <= FRAME_DURATION_SECONDS
                and words[index - 1]['timestamp'][0] < start < end
            ):
                words[index - 1]['timestamp'][1] = start
                previous_end = start
            else:
                _reject(
                    ValidationReason.WORD_CLOCK,
                    'overlap',
                    index=index,
                    start=f'{start:.3f}',
                    previous_end=f'{previous_end:.3f}',
                )
        if end <= start:
            _reject(
                ValidationReason.WORD_CLOCK,
                'nonpositive_duration',
                index=index,
                start=f'{start:.3f}',
                end=f'{end:.3f}',
            )
        # Reject coarse CJK blocks even when the server returns the full transcript.
        split_count = len(alignment_text(word['word']).split())
        if split_count != 1:
            _reject(
                ValidationReason.WORD_CLOCK,
                'coarse_token',
                index=index,
                split_count=split_count,
                char_len=len(word['word'].strip()),
            )
        previous_end = end
        word['word'] = word['word'].strip()
    aligned_letters = _letters(''.join(w['word'] for w in words))
    if expected_letters != aligned_letters:
        _reject(
            ValidationReason.WORD_CLOCK,
            'transcript_mismatch',
            text_letters=len(expected_letters),
            word_letters=len(aligned_letters),
            word_count=len(words),
        )
    return words


class CohereVLLMWords:
    def __init__(self):
        if os.environ['BATCH_PIPELINE_COHERE2_VLLM_URL'] != ENDPOINT:
            raise ValueError('Cohere transcription requires the fixed pod loopback endpoint')
        concurrency = int(os.getenv('BATCH_PIPELINE_COHERE2_CONCURRENCY', '4'))
        if concurrency not in (4, 16):
            raise ValueError('Cohere concurrency must be 4 or 16')
        self.pool = ThreadPoolExecutor(max_workers=concurrency)
        # Never forward recordings to a proxy or follow a redirect, even within the cluster.
        self.client = httpx.Client(trust_env=False, follow_redirects=False, timeout=180)

    def _window(self, samples):
        audio = BytesIO()
        with wave.open(audio, 'wb') as stream:
            stream.setparams((1, 2, 16000, 0, 'NONE', ''))
            stream.writeframes(np.clip(np.floor(samples * 32768), -32768, 32767).astype('<i2').tobytes())
        wav_bytes = audio.getvalue()
        duration = len(samples) / 16000
        last_error: BatchValidationError | None = None
        for temperature in RETRY_TEMPERATURES:
            try:
                response = self.client.post(
                    ENDPOINT,
                    data={
                        'model': 'cohere',
                        'response_format': 'verbose_json',
                        'timestamp_granularities[]': 'word',
                        'temperature': temperature,
                    },
                    files={'file': ('window.wav', wav_bytes, 'audio/wav')},
                )
                response.raise_for_status()
                words = timed_words(response.json(), duration)
                if temperature != '0':
                    logger.info(
                        'event=cohere2_temperature_retry_recovered temperature=%s duration=%.3f word_count=%d',
                        temperature,
                        duration,
                        len(words),
                    )
                    try:
                        record_fallback(
                            component='stt_prerecorded',
                            from_mode='cohere2_vllm_greedy',
                            to_mode='cohere2_vllm_temperature_retry',
                            reason='other',
                            outcome='recovered',
                        )
                    except Exception:
                        pass  # Observability cannot alter transcription output.
                return words
            except _RetryableWindowError as error:
                last_error = error
                continue
            except BatchValidationError as error:
                return error
            except (httpx.HTTPError, ValueError, KeyError, TypeError, OverflowError):
                # No raw response, transcript or transport exception crosses the worker boundary.
                return BatchValidationError(ValidationReason.WORD_SHAPE)
        try:
            record_fallback(
                component='stt_prerecorded',
                from_mode='cohere2_vllm_greedy',
                to_mode='cohere2_vllm_temperature_retry',
                reason='other',
                outcome='exhausted',
            )
        except Exception:
            pass
        assert last_error is not None
        return last_error

    def transcribe_batch(self, samples, *, before_launch=None):
        if not samples:
            return []
        if before_launch is not None:
            before_launch()
        return list(self.pool.map(self._window, samples))
