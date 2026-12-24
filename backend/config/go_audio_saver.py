"""Settings of the playback saver pod. No Cloud Run service sets them, so there the key is empty and the flag off."""

import os


def audio_saver_key() -> str:
    return os.getenv('GO_BATCH_AUDIO_SAVER_KEY', '')


def saver_chunks_only() -> bool:
    return os.getenv('GO_BATCH_AUDIO_SAVER_CHUNKS_ONLY') == 'true'
