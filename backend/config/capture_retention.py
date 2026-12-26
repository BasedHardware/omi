"""A retained capture must never enter automatic processing or cleanup.

Presence (even a malformed value) fences recovery, matching the stock index.
"""

RETAINED_AT = 'retained_without_transcription_at'
