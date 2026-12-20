"""One bounded diagnostic line for a sync Opus frame that libopus refused (SCA-6694).

Every field is a closed-vocabulary token or a bounded integer: the line never
carries a uid, path, filename, device id or audio bytes, so it can be logged at
WARNING on every refusal.
"""

import logging
import re
from typing import Optional

EVENT = 'sync_opus_decode_failure'

# libopus error codes (opus_defines.h) and the token each maps to. opuslib's
# OpusError keeps the code; its str() is opus_strerror(), so OPUS_INVALID_PACKET
# (-4) prints as "corrupted stream".
_ERROR_BY_CODE = {
    -1: 'bad_arg',
    -2: 'buffer_too_small',
    -3: 'internal_error',
    -4: 'corrupted_stream',
    -5: 'unimplemented',
    -6: 'invalid_state',
    -7: 'alloc_fail',
}
_ERROR_BY_MESSAGE = {
    'invalid argument': 'bad_arg',
    'buffer too small': 'buffer_too_small',
    'internal error': 'internal_error',
    'corrupted stream': 'corrupted_stream',
    'invalid packet': 'invalid_packet',
    'request not implemented': 'unimplemented',
    'invalid state': 'invalid_state',
    'memory allocation failed': 'alloc_fail',
}
# Codec names the app writes (``mapCodecToName``): opus, opus_fs320, pcm16,
# pcm8, aac, lc3_fs1030; mulaw kept for older names.
_CODEC_TOKENS = frozenset({'opus', 'pcm8', 'pcm16', 'mulaw8', 'mulaw16', 'aac', 'lc3'})
_CODEC_SUFFIX = re.compile(r'fs\d{1,6}')
_FS_PATTERN = re.compile(r'_fs(\d+)')
_MAX_TOKEN_INT = 10**6


def classify_opus_error(error: BaseException) -> tuple[str, Optional[int]]:
    """Return (token, libopus code) with the token from a closed vocabulary."""
    code = getattr(error, 'code', None)
    if isinstance(code, int) and not isinstance(code, bool) and code in _ERROR_BY_CODE:
        return _ERROR_BY_CODE[code], code
    try:
        message = str(error).strip().lower()
    except Exception:
        message = ''
    return _ERROR_BY_MESSAGE.get(message, 'other'), None


def filename_codec_fields(filename: str) -> tuple[str, str]:
    """Return the filename's codec token and ``_fs`` value, both bounded.

    ``fs`` is read exactly as the decoder reads it (first ``_fs<n>`` match).
    The codec token comes from a closed set; ``opus_fs320`` and ``lc3_fs1030``
    keep their suffix.
    """
    fields = filename.lower().split('.', 1)[0].split('_')
    codec = 'none'
    # The codec field sits right before the numeric sample-rate field
    # (``audio_<device>_<codec>_<rate>_<channels>_fs<n>_...``); prefer that
    # position so a device name that happens to equal a codec does not win.
    for index, field in enumerate(fields):
        if field not in _CODEC_TOKENS:
            continue
        token, after = field, index + 1
        if after < len(fields) and field in ('opus', 'lc3') and _CODEC_SUFFIX.fullmatch(fields[after]):
            token, after = f'{field}_{fields[after]}', after + 1
        if after < len(fields) and fields[after].isdigit():
            codec = token
            break
        if codec == 'none':
            codec = token
    match = _FS_PATTERN.search(filename)
    if not match:
        fs = 'none'
    else:
        digits = match.group(1)
        fs = digits if len(digits) <= 6 else 'other'
    return codec, fs


def _toc(frame: bytes) -> tuple[str, str]:
    if not frame:
        return 'none', 'none'
    return str(frame[0] >> 3), str(frame[0] & 3)


def _bounded(value: int) -> int:
    return max(0, min(int(value), _MAX_TOKEN_INT))


def format_opus_decode_failure(
    *,
    error: BaseException,
    filename: str,
    frame_index: int,
    frame: bytes,
    first_frame: Optional[bytes],
    decoded_frames: int,
) -> str:
    token, code = classify_opus_error(error)
    codec, fs = filename_codec_fields(filename)
    toc_config, toc_code = _toc(frame)
    frame0_toc_config, _ = _toc(first_frame if first_frame is not None else frame)
    return (
        f'event={EVENT} error={token} error_code={code if code is not None else "none"} '
        f'exception_type={type(error).__name__} frame_index={_bounded(frame_index)} '
        f'frame_len={_bounded(len(frame))} toc_config={toc_config} toc_code={toc_code} '
        f'frame0_toc_config={frame0_toc_config} codec={codec} fs={fs} decoded_frames={_bounded(decoded_frames)}'
    )


def log_opus_decode_failure(
    logger: logging.Logger,
    *,
    error: BaseException,
    filename: str,
    frame_index: int,
    frame: bytes,
    first_frame: Optional[bytes],
    decoded_frames: int,
) -> None:
    """Never raises: a diagnostic must not change the decoder's outcome."""
    try:
        line = format_opus_decode_failure(
            error=error,
            filename=filename,
            frame_index=frame_index,
            frame=frame,
            first_frame=first_frame,
            decoded_frames=decoded_frames,
        )
        logger.warning('%s', line)
    except Exception:
        logger.warning('event=%s error=diagnostic_failed', EVENT)
