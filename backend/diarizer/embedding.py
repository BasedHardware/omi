import os
import threading
import uuid
import wave
from functools import lru_cache
from typing import Any, BinaryIO, Dict, List, cast

import torch  # type: ignore[reportMissingImports]  # torch not installed in dev venv
import torchaudio  # type: ignore[reportMissingImports]  # torchaudio not installed in dev venv
from fastapi import HTTPException, UploadFile
from pyannote.audio import Model, Inference  # type: ignore[reportMissingImports]  # pyannote.audio not installed in dev venv

# Minimum audio duration (seconds) for speaker embedding extraction.
# Audio shorter than this crashes wespeaker fbank (see issue #4572).
MIN_EMBEDDING_AUDIO_DURATION = float(os.getenv("MIN_EMBEDDING_AUDIO_DURATION", "0.5"))

_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_UPLOAD_COPY_CHUNK_BYTES = 1024 * 1024
# Endpoint threads share one model per version; run one forward pass per version at a time.
_INFERENCE_LOCKS: Dict[int, threading.Lock] = {1: threading.Lock(), 2: threading.Lock()}


def _save_upload_bounded(src: BinaryIO, dst: BinaryIO, max_bytes: int = _MAX_UPLOAD_BYTES) -> None:
    total = 0
    while chunk := src.read(_UPLOAD_COPY_CHUNK_BYTES):
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="Audio file exceeds maximum size of 50 MiB")
        dst.write(chunk)


def _get_audio_duration_from_file(file_path: str) -> float:
    """Get duration in seconds from an audio file on disk. Returns 0.0 on failure.
    Tries stdlib wave first (header-only, fast) then falls back to torchaudio.info()
    for non-WAV formats (mp3, flac, ogg, etc.)."""
    try:
        with wave.open(file_path, "rb") as wf:
            framerate = wf.getframerate()
            if framerate <= 0:
                return 0.0
            return wf.getnframes() / framerate
    except (wave.Error, EOFError, OSError):
        pass
    try:
        info = cast(Any, torchaudio.info(file_path))  # type: ignore[reportUnknownMemberType]  # torchaudio untyped
        if info.sample_rate <= 0:
            return 0.0
        return info.num_frames / info.sample_rate
    except Exception:
        return 0.0


def _validate_audio_duration(file_path: str) -> None:
    """Validate audio duration is above the minimum threshold. Raises HTTPException if too short."""
    duration = _get_audio_duration_from_file(file_path)
    if duration < MIN_EMBEDDING_AUDIO_DURATION:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "audio_too_short",
                "min_duration": MIN_EMBEDDING_AUDIO_DURATION,
                "actual_duration": round(duration, 3),
            },
        )


@lru_cache(maxsize=2)
def _get_inference(version: int) -> Any:
    device: Any = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if version == 2:
        model = Model.from_pretrained(
            "pyannote/wespeaker-voxceleb-resnet34-LM",
            revision="837717ddb9ff5507820346191109dc79c958d614",
            token=os.getenv('HUGGINGFACE_TOKEN'),
        )
    else:
        model = Model.from_pretrained("pyannote/embedding", token=os.getenv('HUGGINGFACE_TOKEN'))
    inference = Inference(model, window="whole")
    inference.to(device)
    return inference


def initialize_embeddings(*, batch_only: bool = False) -> None:
    """Startup-only warmup; failures propagate and prevent readiness."""
    if not batch_only:
        _get_inference(1)
    _get_inference(2)


def embedding_inference(audio: Dict[str, Any]) -> Any:
    with _INFERENCE_LOCKS[1]:
        return _get_inference(1)(audio)


def embedding_inference_v2(audio: Dict[str, Any]) -> Any:
    with _INFERENCE_LOCKS[2]:
        return _get_inference(2)(audio)


os.makedirs('_temp', exist_ok=True)


def _load_audio_for_inference(file_path: str) -> Dict[str, Any]:
    """Load audio into memory to avoid pyannote's TorchCodec file decoder path."""
    waveform, sample_rate = cast(Any, torchaudio.load(file_path))  # type: ignore[reportUnknownMemberType]  # torchaudio untyped
    return {"waveform": waveform, "sample_rate": sample_rate}


def embedding_endpoint(file: UploadFile) -> List[float]:
    """
    Extract speaker embedding from an audio file.

    Args:
        file: Audio file (wav, mp3, etc.)

    Returns:
        Dictionary containing the embedding vector and metadata
    """
    upload_id = str(uuid.uuid4())
    # Sanitize filename to prevent path traversal
    filename = os.path.basename(cast(str, file.filename))
    file_path = f"_temp/{upload_id}_{filename}"

    try:
        # Save uploaded file in chunks to avoid high memory usage
        with open(file_path, 'wb') as f:
            _save_upload_bounded(file.file, f)

        # Validate audio duration before inference (issue #4572)
        _validate_audio_duration(file_path)

        # Preload waveform to avoid pyannote's TorchCodec file decoder path.
        embedding: Any = embedding_inference(_load_audio_for_inference(file_path))

        # Convert numpy array to list for JSON serialization
        return embedding.tolist()

    finally:
        # Clean up temporary file
        if os.path.exists(file_path):
            os.remove(file_path)


def embedding_endpoint_v2(file: UploadFile) -> List[float]:
    """
    Extract speaker embedding from an audio file using wespeaker-voxceleb-resnet34-LM model.

    Args:
        file: Audio file (wav, mp3, etc.)

    Returns:
        Dictionary containing the embedding vector and metadata
    """
    upload_id = str(uuid.uuid4())
    # Sanitize filename to prevent path traversal
    filename = os.path.basename(cast(str, file.filename))
    file_path = f"_temp/{upload_id}_{filename}"

    try:
        # Save uploaded file in chunks to avoid high memory usage
        with open(file_path, 'wb') as f:
            _save_upload_bounded(file.file, f)

        # Validate audio duration before inference (issue #4572)
        _validate_audio_duration(file_path)

        # Preload waveform to avoid pyannote's TorchCodec file decoder path.
        embedding: Any = embedding_inference_v2(_load_audio_for_inference(file_path))

        # Convert numpy array to list for JSON serialization
        return embedding.tolist()

    finally:
        # Clean up temporary file
        if os.path.exists(file_path):
            os.remove(file_path)
