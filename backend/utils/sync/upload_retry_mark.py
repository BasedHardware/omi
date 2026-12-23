"""Tell released phones that a temporary upload refusal is temporary (SCA-10562).

Released apps stop sending a file for good when a 503 arrives 72 hours or more after
that file's first 503. The one 503 they keep retrying, once a day, has the top-level
body code ``record_capture_pending`` and the header ``X-Omi-Record-Retry:
missing-jobs-v1``. ``utils.multipart.settle_upload_refusal`` passes every final
503 of an upload POST through :func:`settle`:

- A 503 that already has that code gets the header, for every client. Before 72 hours,
  and in apps that do not know it, the header does nothing.
- Any other 503 is rewritten to that form only when an ``AFFECTED_BUILDS`` client sent a
  file old enough to be stopped. The code also switches off the phone's account-wide
  pause, so a fresh file keeps the original answer and the pause. An old file whose
  first refusal is recent is not on the daily retry yet. ``MIN_WAIT_SECONDS`` paces it,
  so a phone with many old recordings does not send them all again within a minute.

The metadata probe (``PUT /v2/sync-local-files``) needs its own rule, because released
apps ignore the header on its answers. Once a file is old enough to be stopped, the
probe answers 204 so that the upload itself gets the marked answer.

``SYNC_UPLOAD_RETRY_MARK_ENABLED`` (ops kill, default on) restores the old answers.
"""

import json
import os
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from fastapi.responses import JSONResponse
from prometheus_client import Counter

from utils.product_metrics import sanitize_app_build
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync import capture_receipt_telemetry
from utils.sync.clock_run import capture_clock_run_from_path
from utils.sync.upload_response_attribution import attribute, bounded_reason

SWITCH = 'SYNC_UPLOAD_RETRY_MARK_ENABLED'
CODE = 'record_capture_pending'
HEADER = 'X-Omi-Record-Retry'
VALUE = 'missing-jobs-v1'
# (first, last) store build per platform that stops a file on a late 503. Build numbers are
# shared, so always check the platform. ``None``: no later build has the app fix (SCA-10563)
# yet. Close each range at the last build without it.
AFFECTED_BUILDS: dict[str, tuple[int, int | None]] = {'ios': (1898, None), 'android': (1901, None)}
# A file's first refusal cannot come before its capture. The hour allows for clock skew.
MAX_AGE_SECONDS = 71 * 3600
MIN_WAIT_SECONDS = 3600
# The app reads the reason header before the body code and would still stop the file.
_REPLACED_HEADERS = frozenset({'content-length', 'content-type', 'x-omi-rate-limit-reason', HEADER.lower()})

MARKS = Counter(
    'omi_sync_upload_retry_mark_total',
    'Temporary upload refusals by whether released phones keep retrying them after 72 hours (SCA-10562)',
    ('method', 'outcome', 'client', 'reason'),
)


def enabled() -> bool:
    """Ops kill switch, on unless explicitly off. Read per request."""
    return os.getenv(SWITCH, 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def _affected_client(headers: Mapping[str, str]) -> str | None:
    """``platform_build`` for a build that stops files, else None. Unknown builds are not affected."""
    platform = headers.get('x-app-platform', '').strip().lower()
    build = headers.get('x-app-build', '').strip()
    if platform not in AFFECTED_BUILDS or not (build.isascii() and build.isdigit() and len(build) <= 9):
        return None
    first, last = AFFECTED_BUILDS[platform]
    if int(build) < first or (last is not None and int(build) > last):
        return None
    return f'{platform}_{sanitize_app_build(build)}'


def _may_be_stopped(names: Iterable[str]) -> bool:
    """Whether any file is old enough to be stopped, or has a clock that cannot prove it is recent."""
    now = time.time()
    for name in names:
        try:
            age = now - parse_sync_filename_timestamp(name, enforce_window=False)
        except (ArithmeticError, IndexError, ValueError):
            return True
        if not 0 <= age < MAX_AGE_SECONDS or capture_clock_run_from_path(name):
            return True
    return False


def _body(answer: Any) -> dict[str, Any]:
    try:
        body = json.loads(answer.body)
    except (AttributeError, TypeError, ValueError):
        return {}  # A raised or streamed answer has no typed body.
    return body if isinstance(body, dict) else {}


def _daily_retry_form(answer: Any, body: dict[str, Any]) -> JSONResponse:
    headers = {key: value for key, value in answer.headers.items() if key.lower() not in _REPLACED_HEADERS}
    retry_after = next((value for key, value in headers.items() if key.lower() == 'retry-after'), '')
    seconds = int(retry_after) if retry_after.isascii() and retry_after.isdigit() else 0
    detail = body.get('detail') or getattr(answer, 'detail', None)
    response = JSONResponse(
        status_code=503,
        headers={**headers, HEADER: VALUE},
        content={
            'code': CODE,
            'detail': detail if isinstance(detail, str) else 'Sync is temporarily unavailable; retain local audio',
            # The phone waits for the longer of this and Retry-After.
            'retry_after_seconds': max(seconds, MIN_WAIT_SECONDS),
        },
        background=getattr(answer, 'background', None),
    )
    # Upload attribution must keep naming the original refusal.
    _, reason, branch, memo = attribute(answer)
    capture_receipt_telemetry.mark(response, reason=reason, branch=branch, memo=memo)
    return response


def settle(answer: Any, headers: Mapping[str, str], names: Sequence[str]) -> Any:
    """The final form of one upload POST's 503, returned or raised. Counts what the phone will see."""
    _, reason, branch, _ = attribute(answer)
    reason = bounded_reason(reason)
    if reason == capture_receipt_telemetry.UNKNOWN:
        reason = branch
    client = _affected_client(headers)
    body = _body(answer)
    outcome = 'plain'
    if enabled():
        if body.get('code') == CODE:
            answer.headers[HEADER] = VALUE
        elif client is not None:
            if not names or _may_be_stopped(names):  # No name cannot prove a recent file.
                answer, outcome = _daily_retry_form(answer, body), 'converted'
            else:
                outcome = 'recent'
    if outcome != 'converted' and (answer.headers or {}).get(HEADER) == VALUE:
        outcome = 'marked'
    MARKS.labels(method='POST', outcome=outcome, client=client or 'other', reason=reason).inc()
    return answer


def must_upload(claims: Iterable[dict[str, str]]) -> bool:
    """Whether a probe refusal could stop one of these files for good."""
    if not enabled() or not _may_be_stopped(claim['name'] for claim in claims):
        return False
    MARKS.labels(method='PUT', outcome='probe_to_upload', client='other', reason='-').inc()
    return True
