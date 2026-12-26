"""CWE-209: desktop TTS promotion errors must not leak to clients.

The fix pattern (mirroring google_calendar.py and PR #20896): full exception
detail goes to server-side logs via ``logger.error(..., exc_info=True)`` with
secret/PII scrubbing per the logging policy; the client-facing HTTPException
detail is a fixed generic message.

Hermetic: every external dependency is patched in-process; the network guard
in tests/conftest.py blocks any real outbound call.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

import routers.desktop_tts_updates as tts_updates_mod

PROMOTE_GENERIC_DETAIL = "Failed to promote release"

# Leak classes, not just one string: paths, connection strings, tokens, tracebacks.
LEAK_MARKERS = [
    "/etc/",
    "/var/",
    "/home/",
    "C:\\",
    "\\secrets\\",
    "api.github.com",
    ":443",
    "redis://",
    "Connection refused",
    "ghp_",
    "ghs_",
    "gho_",
    "Bearer",
    "sk-",
    "token=",
    "PERMISSION_DENIED",
    "Traceback (most recent call last)",
    'File "',
]


def _assert_sanitized(exc, expected_detail):
    assert exc.status_code in (400, 404, 500)
    assert exc.detail == expected_detail
    for marker in LEAK_MARKERS:
        assert marker not in exc.detail, f"leaked into client response: {marker!r}"


class TestPromoteReleaseSanitization:
    """desktop_tts_updates.py — manifest/datastore internals stay server-side."""

    def _call_promote(self, boom):
        with (
            patch.object(tts_updates_mod, "_release_authorized", return_value=True),
            patch.object(tts_updates_mod, "_promote_release", side_effect=boom),
        ):
            return asyncio.run(tts_updates_mod.promote_release(SimpleNamespace(doc_id="d1"), x_release_secret="s3cret"))

    def test_value_error_detail_is_sanitized(self):
        def boom(*args, **kwargs):
            raise ValueError(
                'PERMISSION_DENIED: firestore doc "users/u1/desktop_releases/9921" '
                "manifest write blocked (service account svc-updates@based-hardware.iam)"
            )

        with pytest.raises(HTTPException) as ei:
            self._call_promote(boom)
        assert ei.value.status_code == 400
        _assert_sanitized(ei.value, PROMOTE_GENERIC_DETAIL)

    def test_generic_error_detail_already_generic(self):
        def boom(*args, **kwargs):
            raise RuntimeError("Traceback (most recent call last): ... db_executor pool exhausted")

        with pytest.raises(HTTPException) as ei:
            self._call_promote(boom)
        assert ei.value.status_code == 400
        _assert_sanitized(ei.value, PROMOTE_GENERIC_DETAIL)
