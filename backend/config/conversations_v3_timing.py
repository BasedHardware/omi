"""When a pause ends a conversation. Apart from the other v3 settings, which pull Redis and Cloud Tasks into the GPU worker."""

import os

DEFAULT_BOUNDARY_SECONDS = 300


def _boundary_seconds(key: str, maximum: int) -> int:
    try:
        value = int(os.getenv(key, str(DEFAULT_BOUNDARY_SECONDS)))
    except ValueError:
        return DEFAULT_BOUNDARY_SECONDS
    return value if 120 <= value <= maximum else DEFAULT_BOUNDARY_SECONDS


def boundary_seconds(*, cohesion: bool) -> tuple[int, int]:
    if not cohesion:
        return DEFAULT_BOUNDARY_SECONDS, DEFAULT_BOUNDARY_SECONDS
    return (
        _boundary_seconds('CONVERSATIONS_V3_SILENCE_GAP_SECONDS', 1800),
        _boundary_seconds('CONVERSATIONS_V3_LOCK_SECONDS', 3600),
    )
