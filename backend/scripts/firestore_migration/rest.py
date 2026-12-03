"""Firestore REST access shared by the region-migration tools (SCA-6184).

REST rather than the gRPC client: long agent-tier reads over gRPC time out on
operator hosts, and the Admin API (indexes, fields, databases) is REST-only in
practice. Every call is counted so each run can print what it read.
"""

from __future__ import annotations

import random
import time
from typing import Any, Callable, Iterator, Mapping

API = 'https://firestore.googleapis.com/v1'
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class FirestoreRestError(RuntimeError):
    """A Firestore REST call failed after its retries."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def database_path(project: str, database: str) -> str:
    return f'projects/{project}/databases/{database}'


def default_session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
    return AuthorizedSession(credentials)


class Api:
    """A thin retrying wrapper over an authorized requests-like session."""

    def __init__(self, session=None, *, max_attempts: int = 6, sleep: Callable[[float], None] = time.sleep):
        self.session = session if session is not None else default_session()
        self.max_attempts = max_attempts
        self.sleep = sleep
        self.calls = 0

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: Any = None,
        retryable: frozenset[int] = RETRYABLE_STATUS,
    ) -> Any:
        url = path if path.startswith('https://') else f'{API}/{path}'
        for attempt in range(1, self.max_attempts + 1):
            self.calls += 1
            response = self.session.request(method, url, params=params, json=body, timeout=300)
            status = response.status_code
            if status < 400:
                return response.json() if response.content else {}
            if status in retryable and attempt < self.max_attempts:
                self.sleep(min(60.0, 2.0**attempt) * (0.5 + random.random() / 2))
                continue
            raise FirestoreRestError(f'{method} {url} -> {status}: {response.text[:500]}', status)
        raise AssertionError('unreachable')

    def paged(self, path: str, key: str, params: Mapping[str, Any] | None = None) -> Iterator[Mapping[str, Any]]:
        query = dict(params or {})
        while True:
            page = self.request('GET', path, params=query)
            yield from page.get(key, [])
            token = page.get('nextPageToken')
            if not token:
                return
            query['pageToken'] = token
