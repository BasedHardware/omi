"""Shared response bounds for Go batch admission and status RPCs."""

import httpx


class GoAdmissionUnavailable(RuntimeError):
    """No public success receipt can be issued."""


class GoAdmissionRefused(GoAdmissionUnavailable):
    """Definitive: workerd refused the request (403/422) or it was never sent.

    Every other failure is ambiguous: workerd may still have admitted it.
    """


def read_workerd_receipt(response: httpx.Response, limit: int) -> bytearray:
    body = bytearray()
    for chunk in response.iter_bytes(chunk_size=limit + 1):
        if len(body) + len(chunk) > limit:
            raise ValueError('workerd receipt exceeds the response limit')
        body.extend(chunk)
    return body
