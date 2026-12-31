"""One loopback request per VAD window. Preserve input order and per-window failures."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import os
import wave

import httpx
import numpy as np

from utils.batch_pipeline.cohere_text import alignment_text
from utils.batch_pipeline.word_validation import BatchValidationError, ValidationReason, validate_words

ENDPOINT = 'http://127.0.0.1:8000/v1/audio/transcriptions'


def timed_words(response, duration):
    text = response['text']
    rows = response['words']
    if not isinstance(text, str) or not isinstance(rows, list):
        raise BatchValidationError(ValidationReason.WORD_SHAPE)
    if not text.strip() or not rows:
        raise BatchValidationError(ValidationReason.EMPTY_ASR)
    words = validate_words([{'word': row['word'], 'timestamp': [row['start'], row['end']]} for row in rows], duration)
    previous_end = 0.0
    for word in words:
        start, end = word['timestamp']
        # Reject coarse CJK blocks even when the server returns the full transcript.
        if start < previous_end or end <= start or len(alignment_text(word['word']).split()) != 1:
            raise BatchValidationError(ValidationReason.WORD_CLOCK)
        previous_end = end
        word['word'] = word['word'].strip()
    if ''.join(text.split()) != ''.join(w['word'] for w in words):
        raise BatchValidationError(ValidationReason.WORD_CLOCK)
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
