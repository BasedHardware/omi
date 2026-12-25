"""Shared Firestore retry policies for calls that carry their own time limit.

``timeout`` alone does not limit a call: the SDK's default policy keeps
retrying a read for 300 seconds and a write for 60, each attempt after the
limit carrying a timeout of 0. ``within(seconds)`` limits the call and its
retries together, so a brief failure still recovers.

The Firestore query and aggregation stream hooks call
``retry._predicate(exc)`` on every mid-stream error, so ``retry=None`` (the
usual way to disable gapic retries) crashes there with
``AttributeError`` and masks the real failure. ``FIRESTORE_NO_RETRY`` is a
``Retry`` object whose predicate rejects every error: one attempt inside
the caller's deadline, then the original error propagates.
"""

import time
from typing import Any

from google.api_core import exceptions, retry

FIRESTORE_NO_RETRY = retry.Retry(predicate=lambda _exc: False)

# The SDK's own default policies. A write that may have committed is not sent again.
_WRITE_ERRORS = (exceptions.ResourceExhausted, exceptions.ServiceUnavailable)
_READ_ERRORS = (*_WRITE_ERRORS, exceptions.DeadlineExceeded, exceptions.InternalServerError)


def within(seconds: float, *, write: bool = False) -> dict[str, Any]:
    """Call options that end one Firestore call, retries included, after ``seconds``.

    Use as ``ref.get(**within(10))`` or ``ref.update(row, **within(10, write=True))``. A query whose
    stream breaks after it returned rows may resume once inside the limit, which starts a new one.
    """
    errors = _WRITE_ERRORS if write else _READ_ERRORS
    ends = time.monotonic() + seconds
    policy = retry.Retry(
        predicate=lambda error: isinstance(error, errors) and time.monotonic() < ends,
        initial=0.1,
        maximum=60.0,
        multiplier=1.3,
        timeout=seconds,
    )
    return {'timeout': seconds, 'retry': policy}
