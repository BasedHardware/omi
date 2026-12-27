"""Repeatable source checks for integration notifications only."""

import time
from copy import copy
from dataclasses import dataclass
from typing import Callable

from google.auth.transport.requests import AuthorizedSession


@dataclass(frozen=True)
class PerAttempt:
    check: Callable[[], bool]

    def __call__(self):
        return self.check()


class _CheckedSession(AuthorizedSession):
    def __init__(self, credential, check):
        super().__init__(credential)
        self.check = check

    def send(self, request, **kwargs):
        # Preserve FCM's 500/503 retry schedule, with no transparent transport retries.
        for delay in (0, 0, 1, 2, 4):
            if delay:
                time.sleep(delay)
            if not self.check():
                raise RuntimeError("Notification no longer current")
            response = super().send(request, **kwargs)
            if response.status_code not in (500, 503) or delay == 4:
                return response
            response.close()


def send_checked(messaging, messages, check):
    # Firebase Admin exposes no per-request hook on send_each. Use a private
    # client for this batch, preserving SDK encoding, authentication and errors.
    service = copy(messaging._get_messaging_service(None))
    client = service._client
    with _CheckedSession(service._credential, check) as session:
        session.trust_env = client.session.trust_env
        service._client = type(client)(session=session, retries=False, timeout=client.timeout)
        return service.send_each(messages)
