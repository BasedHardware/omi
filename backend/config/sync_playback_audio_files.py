"""Playback index switches: batch sync projection and derive-on-read of ``audio_files``."""

from config.refactor_modes import default_on

SYNC_PLAYBACK_AUDIO_FILES_ENV = 'SYNC_PLAYBACK_AUDIO_FILES_ENABLED'


def enabled() -> bool:
    return default_on(SYNC_PLAYBACK_AUDIO_FILES_ENV)


def read_derive_enabled() -> bool:
    """Kill switch. Off restores the repair-marker-gated on-open rebuild."""
    return default_on('PLAYBACK_INDEX_READ_DERIVE')
