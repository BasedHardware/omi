import io
import logging
import os
import struct
import wave
from typing import Any

import numpy as np
import httpx
from scipy.spatial.distance import cdist

from config.refactor_modes import shadow_or_serve
from utils.speakers import embedding_cache
from utils.stt import server_text_send

from utils.executors import storage_executor, run_blocking
from utils.http_client import get_stt_aux_client, get_stt_aux_semaphore, get_stt_sync_client
from utils.log_sanitizer import sanitize_provider_error
from utils.observability.fallback import record_fallback
from utils.selfheal_pilot_accounting import configured_rate, cost_row_active, record_paid_call_cost

logger = logging.getLogger(__name__)

# The verification operating point lives in speaker_match.py (numpy-only) so the
# decision policy can be shared and unit-tested without this module's HTTP client.
# Re-exported here because callers and tests historically import it from this module.
from utils.stt.speaker_match import SPEAKER_MATCH_THRESHOLD  # noqa: E402

__all__ = [
    'SPEAKER_MATCH_THRESHOLD',
    'MIN_EMBEDDING_AUDIO_DURATION',
    'speaker_embedding_configured',
    'extract_embedding',
    'extract_embedding_from_bytes',
    'async_extract_embedding',
    'async_extract_embedding_from_bytes',
    'compare_embeddings',
]

# Minimum audio duration (seconds) for speaker embedding extraction.
# Audio shorter than this crashes pyannote wespeaker fbank (see issue #4572).
MIN_EMBEDDING_AUDIO_DURATION = float(os.getenv("MIN_EMBEDDING_AUDIO_DURATION", "0.5"))


def _get_wav_duration(audio_data: bytes) -> float:
    """Get duration in seconds from WAV bytes. Returns 0.0 on parse failure."""
    try:
        with wave.open(io.BytesIO(audio_data), "rb") as wf:
            framerate = wf.getframerate()
            if framerate <= 0:
                return 0.0
            return wf.getnframes() / framerate
    except (wave.Error, EOFError, struct.error):
        return 0.0


_unconfigured_warned = False


def _speaker_embedding_url() -> str:
    url = os.getenv('HOSTED_SPEAKER_EMBEDDING_API_URL')
    return url.strip() if url else ''


def _warn_unconfigured() -> None:
    """Emit one process-wide warning when speaker embedding is off due to config."""
    global _unconfigured_warned
    if _unconfigured_warned:
        return
    _unconfigured_warned = True
    logger.warning('HOSTED_SPEAKER_EMBEDDING_API_URL is unset; speaker embedding is disabled on this process')
    record_fallback(
        component='other',
        from_mode='speaker_embedding',
        to_mode='unlabeled',
        reason='config_incomplete',
        outcome='degraded',
        log=logger,
    )


def speaker_embedding_configured() -> bool:
    """Return whether this process can call the hosted speaker-embedding API."""
    if _speaker_embedding_url():
        return True
    _warn_unconfigured()
    return False


def _get_api_url() -> str:
    """Get the speaker embedding API URL from environment."""
    url = _speaker_embedding_url()
    if not url:
        _warn_unconfigured()
        raise ValueError("HOSTED_SPEAKER_EMBEDDING_API_URL environment variable not set")
    return url


def _record_pilot_embedding_call() -> None:
    rate = configured_rate('SELFHEAL_PILOT_EMBEDDING_USD_PER_CALL')
    if cost_row_active() and rate is None:
        raise RuntimeError('selfheal_pilot_embedding_unpriced')
    if rate is not None:
        record_paid_call_cost('embedding', rate)


def _sync_request_timeout(timeout: float) -> httpx.Timeout:
    return httpx.Timeout(
        connect=min(timeout, 5.0),
        read=timeout,
        write=min(timeout, 30.0),
        pool=min(timeout, 5.0),
    )


def extract_embedding(audio_path: str) -> np.ndarray[Any, Any]:
    """
    Extract speaker embedding from an audio file using hosted API.

    Args:
        audio_path: Path to audio file (wav format recommended)

    Returns:
        numpy array of shape (1, D) where D is embedding dimension
    """
    api_url = _get_api_url()

    audio_data = _read_file(audio_path)
    cache_key, cached = _cached(audio_data, api_url)
    if cached is not None:
        return cached
    with io.BytesIO(audio_data) as f:
        files = {'file': (os.path.basename(audio_path), f, 'audio/wav')}
        _record_pilot_embedding_call()
        response = get_stt_sync_client().post(f"{api_url}/v2/embedding", files=files)
        response.raise_for_status()

    result = response.json()

    # Handle both formats: direct array or {"embedding": [...]}
    if isinstance(result, list):
        embedding = np.array(result, dtype=np.float32)
    else:
        embedding = np.array(result['embedding'], dtype=np.float32)

    # Ensure shape is (1, D)
    if embedding.ndim == 1:
        embedding = embedding.reshape(1, -1)

    if cache_key is not None:
        embedding_cache.put(cache_key, embedding)
    return embedding


def extract_embedding_from_bytes(
    audio_data: bytes,
    filename: str = "audio.wav",
    *,
    client: httpx.Client | None = None,
    timeout: float = 60.0,
    use_cache: bool = True,
) -> np.ndarray[Any, Any]:
    """
    Extract speaker embedding from audio bytes using hosted API.

    Args:
        audio_data: Raw audio bytes (wav format)
        filename: Filename to use in the request
        client: Reused connection pool for callers embedding many clips in a row
        timeout: Per-request timeout in seconds

    Returns:
        numpy array of shape (1, D) where D is embedding dimension

    Raises:
        ValueError: If audio is too short for speaker embedding
    """
    duration = _get_wav_duration(audio_data)
    if duration < MIN_EMBEDDING_AUDIO_DURATION:
        raise ValueError(f"Audio too short for speaker embedding: {duration:.3f}s < {MIN_EMBEDDING_AUDIO_DURATION}s")

    api_url = _get_api_url()

    use_cache = use_cache and not server_text_send.guarded_source()
    cache_key, cached = _cached(audio_data, api_url) if use_cache else (None, None)
    if cached is not None:
        return cached
    files = {'file': (filename, audio_data, 'audio/wav')}
    post = client.post if client is not None else get_stt_sync_client().post
    _record_pilot_embedding_call()
    server_text_send.check_source()
    response = post(f"{api_url}/v2/embedding", files=files, timeout=_sync_request_timeout(timeout))
    response.raise_for_status()

    result = response.json()

    # Handle both formats: direct array or {"embedding": [...]}
    if isinstance(result, list):
        embedding = np.array(result, dtype=np.float32)
    else:
        embedding = np.array(result['embedding'], dtype=np.float32)

    # Ensure shape is (1, D)
    if embedding.ndim == 1:
        embedding = embedding.reshape(1, -1)

    if cache_key is not None:
        embedding_cache.put(cache_key, embedding)
    return embedding


def _cached(audio_data: bytes, api_url: str):
    if not shadow_or_serve('SPEAKER_EVIDENCE_MODE'):
        return None, None
    cache_key = embedding_cache.key(audio_data, f'{api_url}:{embedding_cache.MODEL_ID}')
    return cache_key, embedding_cache.get(cache_key)


def _read_file(path: str) -> bytes:
    with open(path, 'rb') as f:
        return f.read()


async def async_extract_embedding(audio_path: str) -> np.ndarray[Any, Any]:
    """Async version of extract_embedding using httpx.AsyncClient."""
    api_url = _get_api_url()
    client = get_stt_aux_client()

    file_data = await run_blocking(storage_executor, _read_file, audio_path)

    cache_key, cached = _cached(file_data, api_url)
    if cached is not None:
        return cached
    files = {'file': (os.path.basename(audio_path), file_data, 'audio/wav')}
    try:
        _record_pilot_embedding_call()
        async with get_stt_aux_semaphore():
            response = await client.post(f"{api_url}/v2/embedding", files=files)
        response.raise_for_status()
    except Exception as e:
        logger.error('async_extract_embedding failed: %s', sanitize_provider_error(e))
        raise

    result = response.json()
    if isinstance(result, list):
        embedding = np.array(result, dtype=np.float32)
    else:
        embedding = np.array(result['embedding'], dtype=np.float32)

    if embedding.ndim == 1:
        embedding = embedding.reshape(1, -1)
    if cache_key is not None:
        embedding_cache.put(cache_key, embedding)
    return embedding


async def async_extract_embedding_from_bytes(audio_data: bytes, filename: str = "audio.wav") -> np.ndarray[Any, Any]:
    """Async version of extract_embedding_from_bytes using httpx.AsyncClient."""
    duration = _get_wav_duration(audio_data)
    if duration < MIN_EMBEDDING_AUDIO_DURATION:
        raise ValueError(f"Audio too short for speaker embedding: {duration:.3f}s < {MIN_EMBEDDING_AUDIO_DURATION}s")

    api_url = _get_api_url()
    client = get_stt_aux_client()

    cache_key, cached = _cached(audio_data, api_url)
    if cached is not None:
        return cached
    files = {'file': (filename, audio_data, 'audio/wav')}
    try:
        _record_pilot_embedding_call()
        async with get_stt_aux_semaphore():
            response = await client.post(f"{api_url}/v2/embedding", files=files)
        response.raise_for_status()
    except Exception as e:
        logger.error('async_extract_embedding_from_bytes failed: %s', sanitize_provider_error(e))
        raise

    result = response.json()
    if isinstance(result, list):
        embedding = np.array(result, dtype=np.float32)
    else:
        embedding = np.array(result['embedding'], dtype=np.float32)

    if embedding.ndim == 1:
        embedding = embedding.reshape(1, -1)
    if cache_key is not None:
        embedding_cache.put(cache_key, embedding)
    return embedding


def compare_embeddings(embedding1: np.ndarray[Any, Any], embedding2: np.ndarray[Any, Any]) -> float:
    """
    Compare two speaker embeddings using cosine distance.

    Args:
        embedding1: First embedding array (1, D)
        embedding2: Second embedding array (1, D)

    Returns:
        Cosine distance (0.0 = identical, 2.0 = opposite)
        Lower values indicate more similar speakers.
        Returns 2.0 (max distance) if embeddings have different dimensions.
    """
    if embedding1.shape[1] != embedding2.shape[1]:
        return 2.0
    distance = cdist(embedding1, embedding2, metric="cosine")[0, 0]
    return float(distance)
