"""Tell released phones that a recording's temporary refusal is temporary (SCA-10562).

Released apps stop sending a file for good when a 503 arrives 72 hours or more after
that file's first 503. The one 503 they keep retrying, once a day, has the top-level
body code ``record_capture_pending`` and the header ``X-Omi-Record-Retry:
missing-jobs-v1``. Before 72 hours, and in apps that do not know it, the header does
nothing. ``utils.multipart.MultipartMaxPartSizeRoute`` applies it to the final answer.

Account-wide refusals are not converted. The same body code switches off the phone's
account-wide pause, so each remaining recording would be sent straight into the
refusal. They are counted as ``plain``.

The metadata probe (``PUT /v2/sync-local-files``) needs its own rule, because released
apps ignore the header on its answers. Once a file is old enough to be stopped, the
probe answers 204 so that the upload itself gets the marked answer.

``SYNC_UPLOAD_RETRY_MARK_ENABLED`` (ops kill, default on) restores both old answers.
"""

import json
import os
import time
from collections.abc import Iterable
from typing import Any

from prometheus_client import Counter

from utils.request_validation import parse_sync_filename_timestamp
from utils.sync.clock_run import capture_clock_run_from_path

SWITCH = 'SYNC_UPLOAD_RETRY_MARK_ENABLED'
HEADER = 'X-Omi-Record-Retry'
VALUE = 'missing-jobs-v1'
# A file's first refusal cannot come before its capture. The hour allows for clock skew.
PROBE_MAX_AGE_SECONDS = 71 * 3600

MARKS = Counter(
    'omi_sync_upload_retry_mark_total',
    'Temporary upload refusals by whether released phones keep retrying them after 72 hours (SCA-10562)',
    ('method', 'outcome'),
)


def enabled() -> bool:
    """Ops kill switch, on unless explicitly off. Read per request."""
    return os.getenv(SWITCH, 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def _recording_wait(answer: Any) -> bool:
    try:
        body = json.loads(answer.body)
    except (AttributeError, TypeError, ValueError):
        return False  # A raised or streamed answer has no typed body.
    return isinstance(body, dict) and body.get('code') == 'record_capture_pending'


def apply(answer: Any, method: str) -> None:
    """Mark one final 503, returned or raised, and count what the phone will see."""
    if enabled() and _recording_wait(answer):
        answer.headers[HEADER] = VALUE
    marked = (answer.headers or {}).get(HEADER) == VALUE
    MARKS.labels(method=method, outcome='marked' if marked else 'plain').inc()


def must_upload(claims: Iterable[dict[str, str]]) -> bool:
    """Whether a probe refusal could stop one of these files for good."""
    if not enabled():
        return False
    now = time.time()
    for claim in claims:
        name = claim['name']
        try:
            age = now - parse_sync_filename_timestamp(name, enforce_window=False)
        except (IndexError, ValueError):
            break
        if not 0 <= age < PROBE_MAX_AGE_SECONDS or capture_clock_run_from_path(name):
            break  # Old, or a clock that cannot prove the file is recent.
    else:
        return False
    MARKS.labels(method='PUT', outcome='probe_to_upload').inc()
    return True
