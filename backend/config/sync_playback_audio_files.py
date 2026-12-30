"""Batch sync playback: project a sync recording's stored chunks into its ``audio_files``."""

import os

from config.refactor_modes import default_on

SYNC_PLAYBACK_AUDIO_FILES_ENV = 'SYNC_PLAYBACK_AUDIO_FILES_ENABLED'


def enabled() -> bool:
    return default_on(SYNC_PLAYBACK_AUDIO_FILES_ENV)


def pack_spans_enabled() -> bool:
    """Release must first attest to the minimum serving reader format. Unknown versions cannot write."""
    return os.getenv('PLAYBACK_SPAN_READER_VERSION') == 'z1' and default_on('PLAYBACK_PACK_SPANS_ENABLED')
