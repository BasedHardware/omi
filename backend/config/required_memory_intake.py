"""Required capture ownership; submissions captured before the cutoff stay pending."""

import os
from datetime import datetime, timezone

# Historical submissions require retrospective dedupe before becoming visible.
# This is a data boundary, not the unused maintenance-job deploy window.
BACKLOG_CUTOFF = datetime(2026, 10, 26, 7, 55, tzinfo=timezone.utc)
INLINE_TIMEOUT_SECONDS = 12
RETRY_MIN_AGE_MINUTES = 10
RETRY_ITEMS_PER_OWNER = 5


def enabled():
    return os.getenv('MEMORY_REQUIRED_INTAKE_ENABLED', 'true').strip().lower() not in {'false', '0', 'off', 'no'}
