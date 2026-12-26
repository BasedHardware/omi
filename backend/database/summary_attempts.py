"""Count automatic notes attempts on the source speech across Open, delivery and the retry queue.

Projection metadata changes independently of the speech. Keep the full content hash for
persistence checks and memory extraction, where differences in that metadata do matter.
"""

import hashlib
import json

LIMIT = 2
_PREFIX = 'speech:'


def fingerprint(row):
    words = [
        segment.get('original_text') if segment.get('original_text') is not None else segment.get('text', '')
        for segment in row.get('transcript_segments') or []
    ]
    return _PREFIX + hashlib.sha256(json.dumps(words).encode()).hexdigest()


def used(current, source):
    previous = current.get('v3_process_speech_fingerprint') or current.get('v3_process_fingerprint') or ''
    # An older worker hashed the whole projection. Count its outstanding attempts
    # even when a speaker rename makes the previous projection impossible to reproduce.
    if previous == source or (previous and not previous.startswith(_PREFIX)):
        return current.get('v3_process_attempts') or 0
    return 0


def charge(source, count, *, legacy=None):
    # An old worker compares its full projection hash literally. Preserve it alongside
    # the stable speech key so a deployment rollback sees the same outstanding charge.
    return {
        'v3_process_fingerprint': legacy or source,
        'v3_process_speech_fingerprint': source,
        'v3_process_attempts': count + 1,
    }


def already_claimed(previous, generation, key):
    # A paid legacy attempt in this generation must survive the change of hash format.
    prefix = generation + '|'
    return previous == key or (previous.startswith(prefix) and not previous.removeprefix(prefix).startswith(_PREFIX))
