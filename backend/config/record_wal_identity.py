"""Shared validation for phone WAL claims and worker-side deduplication."""

from datetime import datetime
import re
from typing import TypeGuard

MAX_FILES = 20
DIGEST = re.compile('[a-f0-9]{64}')


def valid_digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def aware(stamp) -> TypeGuard[datetime]:
    return isinstance(stamp, datetime) and stamp.tzinfo is not None


def valid_id(value):
    return isinstance(value, str) and value.strip() not in {'', '.', '..', '-'} and '/' not in value
