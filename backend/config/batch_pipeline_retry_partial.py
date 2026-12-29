"""An empty selection never admits work. A trial addresses one recording, not the owner's backlog."""

import os
import re


def selected(record_key: str) -> bool:
    key = os.getenv('SYNC_RECORD_RETRY_PARTIAL_KEY', '')
    return key == record_key and re.fullmatch('[0-9a-f]{64}', key) is not None
