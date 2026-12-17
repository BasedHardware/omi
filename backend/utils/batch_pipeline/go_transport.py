"""Shared response bounds for Go batch admission and status RPCs."""

from enum import StrEnum

import httpx


class AdmissionFailure(StrEnum):
    PREFLIGHT = 'preflight'
    IDENTITY = 'identity'
    CONNECT = 'connect'
    TIMEOUT = 'timeout'
    TRANSPORT = 'transport'
    UNAUTHORIZED = 'unauthorized'
    FORBIDDEN = 'forbidden'
    INVALID = 'invalid'
    MISSING = 'missing'
    GONE = 'gone'
    HTTP = 'http'
    RECEIPT_BODY = 'receipt_body'
    RECEIPT_MISMATCH = 'receipt_mismatch'
    STAGED = 'staged'


class GoAdmissionUnavailable(RuntimeError):
    """No public success receipt can be issued."""

    def __init__(self, message: str, *, reason: AdmissionFailure = AdmissionFailure.PREFLIGHT):
        super().__init__(message)
        self.reason = reason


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
