"""Temporary measurement of speech in refused late uploads (SCA-9435). Delete after one full weekday of data."""

import hashlib
import os
from pathlib import Path

# Percent of uploads measured, picked by content hash so it spreads across accounts and is stable across retries.
SAMPLE_PERCENT = 1
MAX_DOCUMENT_READS = 20
MAX_DAILY_SAMPLES = 60_000 // MAX_DOCUMENT_READS


def refused_speech_dir(pid: int | None) -> Path:
    """One process's links to staged files. Under ``syncing/``: a hard link cannot cross filesystems."""
    return Path('syncing') / f'.refused-speech-{pid}'


def refused_speech_selected(content_id: str) -> bool:
    """``ops_kill``, default on: ``RECORD_REFUSED_SPEECH_MEASURE_ENABLED=false`` stops all of its work."""
    if os.getenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'true').strip().lower() in {'false', '0', 'off', 'no'}:
        return False
    return int.from_bytes(hashlib.sha256(content_id.encode()).digest()[:8], 'big') % 100 < SAMPLE_PERCENT
