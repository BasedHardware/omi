"""Temporary measurement of speech in refused late uploads (SCA-9435). Delete by 2027-01-08."""

import hashlib
import os
from pathlib import Path

from config.policy.batch import cohort_bucket

# Percent of uploads measured, picked by content hash so it spreads across accounts and is stable across retries.
SAMPLE_PERCENT = 1
# Accounts pinned to Go are picked by account, then by content hash so that one day fits MAX_DAILY_SAMPLES.
GO_ACCOUNT_PERCENT = 1
GO_SAMPLE_PERCENT = 30
MAX_DOCUMENT_READS = 20
MAX_DAILY_SAMPLES = 60_000 // MAX_DOCUMENT_READS


def refused_speech_dir(pid: int | None) -> Path:
    """One process's links to staged files. Under ``syncing/``: a hard link cannot cross filesystems."""
    return Path('syncing') / f'.refused-speech-{pid}'


def _enabled() -> bool:
    """``ops_kill``, default on: ``RECORD_REFUSED_SPEECH_MEASURE_ENABLED=false`` stops all of its work."""
    return os.getenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def _content_bucket(content_id: str) -> int:
    return int.from_bytes(hashlib.sha256(content_id.encode()).digest()[:8], 'big') % 100


def refused_speech_selected(content_id: str) -> bool:
    return _enabled() and _content_bucket(content_id) < SAMPLE_PERCENT


def go_account_selected(uid: str) -> bool:
    """Whether refused uploads of this account are measured while it is pinned to Go."""
    return _enabled() and cohort_bucket(uid, 'refused-speech-go', bits=64) < GO_ACCOUNT_PERCENT


def go_refused_speech_selected(uid: str, content_id: str) -> bool:
    return go_account_selected(uid) and _content_bucket(content_id) < GO_SAMPLE_PERCENT
