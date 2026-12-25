"""Only new mobile sessions with a server-issued closing reason are eligible.

Do not turn this on yet: ``_finish_registered_capture(create=True)`` in ``utils/conversations/lifecycle.py``
creates the conversation without ``home_list_visible``, and the indexed Home would not show it. Pass that row
through ``home_visibility_index.stamp`` first.
"""

import os


def enabled() -> bool:
    return os.getenv('MOBILE_LATE_UPLOAD_ENABLED') == 'true'


def guard_active() -> bool:
    """Drain existing WAL bindings for the ledger retention window before removing the flag."""
    return os.getenv('MOBILE_LATE_UPLOAD_ENABLED') in ('true', 'drain')
