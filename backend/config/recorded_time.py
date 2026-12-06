"""Recorded-time intake. Ship-on operator rollback switch."""

import os


def late_audio_intake_enabled() -> bool:
    return os.getenv('LATE_AUDIO_SYNC_INTAKE_ENABLED', 'true').strip().lower() not in {'false', 'off', '0', 'no'}
