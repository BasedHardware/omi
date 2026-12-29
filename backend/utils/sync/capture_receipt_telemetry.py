"""Response markers and structured stdout for final sync upload refusals.

SCA-7276. The receipt upload route answers two kinds of 503 under the same body:
designed custody waits that ``designed_refusal`` already marks, and unmarked
exits (lookup/check/write failures, the pre-handler coverage limiter, the
handoff write) that the rollout guard counts as failures. The existing reason
and memo counters aggregate every caller and carry no route label, so
production could not say which branch answered the route's 1,141 503s.

``utils.multipart.MultipartMaxPartSizeRoute`` wraps the route's final response
(returned or raised, after every dependency and the handler) and writes exactly
one JSON stdout line: ``event=capture_receipt_upload_503`` with the exact
``route``, ``status_code``, and a bounded ``reason``, ``branch`` and ``memo``
copied from the object that became the response. Uids, conversation and
recording ids, headers, bodies and audio are never emitted.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterable
from typing import Any

from omi_logging import trace_context

EVENT = 'capture_receipt_upload_503'
ROUTE = '/v2/capture-receipts/upload'
UNKNOWN = 'unknown'

# Carried on the response (or raised HTTPException) that will be the final
# answer. A wrapper that replaces the handler's 503 drops it, so the emitted
# event says ``unknown`` rather than repeating a reason that no longer applies.
MARKER_ATTR = '_capture_receipt_upload_503'

# Closed shape: a new branch or reason must be spelled out at its raise site.
# Everything else folds to ``unknown`` so free text can never reach the record.
_BOUNDED = re.compile(r'[a-z0-9_-]{1,48}')


def bounded(token: object) -> str:
    return token if isinstance(token, str) and _BOUNDED.fullmatch(token) else UNKNOWN


def mark(answer: object, *, reason: object, branch: object = '-', memo: object = '-') -> None:
    """Attach the bounded answer vocabulary to the object that becomes the response."""
    setattr(answer, MARKER_ATTR, (bounded(reason), bounded(branch), bounded(memo)))


def rebranch(answer: object, branch: object) -> None:
    """Keep the recorded reason/memo but name a later failure on the same response."""
    marker = getattr(answer, MARKER_ATTR, None)
    if marker is not None:
        setattr(answer, MARKER_ATTR, (marker[0], bounded(branch), marker[2]))


def emit(event: dict[str, Any], headers: Iterable[tuple[bytes, bytes]] = ()) -> None:
    try:
        trace = trace_context({k: v for k, v in headers if k in (b'traceparent', b'x-cloud-trace-context')})
        project = os.getenv('GOOGLE_CLOUD_PROJECT', '')
        if trace and re.fullmatch(r'[a-z][a-z0-9-]{4,28}[a-z0-9]', project):
            event['logging.googleapis.com/trace'] = f'projects/{project}/traces/{trace[0]}'
    except Exception:
        pass  # Bad trace metadata must not suppress the decision.
    try:
        # Bypass the logging formatter: Cloud Logging parses a bare JSON stdout
        # line into jsonPayload, which keeps reason/branch/memo countable.
        sys.stdout.write(json.dumps(event, separators=(',', ':'), sort_keys=True) + '\n')
        sys.stdout.flush()
    except Exception:
        # Diagnostics must never change the response the client already earned.
        pass
