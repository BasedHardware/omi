"""Batch sync playback: project a sync recording's stored chunks into its ``audio_files``."""

from config.refactor_modes import default_on

SYNC_PLAYBACK_AUDIO_FILES_ENV = 'SYNC_PLAYBACK_AUDIO_FILES_ENABLED'


def enabled() -> bool:
    return default_on(SYNC_PLAYBACK_AUDIO_FILES_ENV)
