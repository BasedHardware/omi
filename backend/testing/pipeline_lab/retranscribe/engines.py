"""Transcription engines for the preview: the product Soniox client, and a deterministic offline fake.

An engine returns ``(words, language)``; words are ``{text, timestamp, speaker}``. A failure raises an
exception that may carry ``kind`` and ``submitted`` (the product's ``SonioxBatchError`` does). The
preview uses ``submitted`` to decide whether a reservation is settled (a paid transcription may exist)
or released (the request provably never created one).
"""

from __future__ import annotations

import hashlib
import os
import threading
from typing import Any, Protocol

from config.prerecorded_stt import SONIOX_HELD_RECOVERY_MODEL


class Engine(Protocol):
    name: str
    model: str
    rate_service: str  # key in the rate card's ``transcription`` table

    def transcribe(self, audio: bytes, seconds: float) -> tuple[list[dict[str, Any]], str]: ...


class SonioxEngine:
    """Calls the product's batch client exactly as production does, with failover admission.

    The client reads ``SONIOX_API_KEY`` from the process environment at call time. This sets it once,
    from the key file, and never from argv or a shell export.
    """

    name = 'soniox'
    rate_service = 'soniox'

    def __init__(self, api_key: str):
        if not api_key:
            raise ValueError('soniox engine needs an API key')
        os.environ['SONIOX_API_KEY'] = api_key
        self.model = SONIOX_HELD_RECOVERY_MODEL

    def transcribe(self, audio: bytes, seconds: float) -> tuple[list[dict[str, Any]], str]:
        from utils.stt import soniox_batch

        return soniox_batch.transcribe(audio, seconds, failover=True)


class FakeEngine:
    """Offline and deterministic: the same audio always yields the same words. Counts its calls.

    Its output is synthetic and mixes scripts on purpose, so counting and joining are exercised.
    """

    name = 'fake'
    rate_service = 'soniox'
    model = 'fake-v1'

    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    def transcribe(self, audio: bytes, seconds: float) -> tuple[list[dict[str, Any]], str]:
        with self._lock:
            self.calls += 1
        digest = hashlib.sha256(audio).digest()
        pieces = ['我们', 'discuss', '项目', 'roadmap', '今天']
        if digest[0] % 2:
            pieces = ['hello', 'world']
        step = max(seconds, 1.0) / len(pieces)
        words = [
            {'text': piece, 'timestamp': [round(i * step, 3), round((i + 1) * step, 3)], 'speaker': 'SPEAKER_00'}
            for i, piece in enumerate(pieces)
        ]
        return words, 'zh' if pieces[0] == '我们' else 'en'


def failure_of(error: BaseException) -> tuple[str, bool]:
    """``(kind, submitted)`` from an engine exception. An unknown failure counts as submitted (conservative)."""
    kind = getattr(error, 'kind', None)
    return (kind if isinstance(kind, str) else 'error'), bool(getattr(error, 'submitted', True))
