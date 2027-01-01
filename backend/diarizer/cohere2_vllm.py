"""One loopback request per VAD window. Preserve input order and per-window failures."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import logging
import os
from typing import NoReturn
import unicodedata
import wave

import httpx
import numpy as np

from utils.batch_pipeline.cohere_text import alignment_text
from utils.batch_pipeline.word_validation import BatchValidationError, ValidationReason, validate_words

ENDPOINT = 'http://127.0.0.1:8000/v1/audio/transcriptions'
logger = logging.getLogger(__name__)


def _letters(text: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKC', text) if c.isalnum())


def _reject(reason: ValidationReason, check: str, **fields: object) -> NoReturn:
    detail = ' '.join(f'{key}={value}' for key, value in fields.items())
    logger.warning('event=cohere2_timed_words_rejected reason=%s check=%s %s', reason.value, check, detail)
    raise BatchValidationError(reason)


def timed_words(response, duration):
    text = response['text']
    rows = response['words']
    if not isinstance(text, str) or not isinstance(rows, list):
        _reject(
            ValidationReason.WORD_SHAPE,
            'response_shape',
            text_type=type(text).__name__,
            rows_type=type(rows).__name__,
        )
    if not text.strip() or not rows:
        _reject(ValidationReason.EMPTY_ASR, 'empty_asr', text_chars=len(text.strip()), word_count=len(rows))
    try:
        words = validate_words(
            [{'word': row['word'], 'timestamp': [row['start'], row['end']]} for row in rows], duration
        )
    except BatchValidationError as error:
        logger.warning(
            'event=cohere2_timed_words_rejected reason=%s check=validate_words word_count=%d duration=%.3f',
            error.reason,
            len(rows),
            duration,
        )
        raise
    previous_end = 0.0
    for index, word in enumerate(words):
        start, end = word['timestamp']
        if start < previous_end:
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
    expected_letters = _letters(text)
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
        try:
            response = self.client.post(
                ENDPOINT,
                data={
                    'model': 'cohere',
                    'response_format': 'verbose_json',
                    'timestamp_granularities[]': 'word',
                    'temperature': '0',
                },
                files={'file': ('window.wav', audio.getvalue(), 'audio/wav')},
            )
            response.raise_for_status()
            return timed_words(response.json(), len(samples) / 16000)
        except BatchValidationError as error:
            return error
        except (httpx.HTTPError, ValueError, KeyError, TypeError, OverflowError):
            # No raw response, transcript or transport exception crosses the worker boundary.
            return BatchValidationError(ValidationReason.WORD_SHAPE)

    def transcribe_batch(self, samples, *, before_launch=None):
        if not samples:
            return []
        if before_launch is not None:
            before_launch()
        return list(self.pool.map(self._window, samples))
