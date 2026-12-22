"""Hermetic tests for the notifications status routes in plugins/notifications/hey_omi.py.

Standard library only: fastapi is replaced with a minimal stub before importing
the module under test so the suite runs without site-packages.
"""

import asyncio
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _install_fastapi_stub():
    fastapi = types.ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code=None, detail=None):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class APIRouter:
        def __init__(self, *args, **kwargs):
            self.paths = []

        def get(self, path, *args, **kwargs):
            self.paths.append(("GET", path))
            return lambda f: f

        def post(self, path, *args, **kwargs):
            self.paths.append(("POST", path))
            return lambda f: f

    fastapi.APIRouter = APIRouter
    fastapi.HTTPException = HTTPException
    sys.modules["fastapi"] = fastapi


_install_fastapi_stub()
import hey_omi  # noqa: E402


class NotificationsRoutesTest(unittest.TestCase):
    def test_question_webhook_is_not_registered(self):
        self.assertEqual(
            sorted(hey_omi.router.paths),
            [("GET", "/health"), ("GET", "/status"), ("GET", "/webhook/setup-status")],
        )

    def test_health_reports_configuration(self):
        env = {"HEY_OMI_APP_ID": "app-1", "OPENAI_API_KEY": "key"}
        with mock.patch.dict(os.environ, env, clear=True):
            res = asyncio.run(hey_omi.health())
        self.assertEqual(res, {"status": "healthy", "service": "notifications", "configured": True})
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(asyncio.run(hey_omi.health())["configured"])

    def test_status_endpoint(self):
        res = asyncio.run(hey_omi.status())
        self.assertIn("uptime", res)
        self.assertIn("configured", res)

    def test_setup_status_endpoint_success_and_error(self):
        res = asyncio.run(hey_omi.setup_status())
        self.assertTrue(res["is_setup_completed"])

        with mock.patch.object(hey_omi, "get_omi_credentials", side_effect=RuntimeError("DB unreachable")):
            with self.assertRaises(hey_omi.HTTPException) as ctx:
                asyncio.run(hey_omi.setup_status())
            self.assertEqual(ctx.exception.status_code, 500)
            self.assertEqual(ctx.exception.detail, "Internal setup error")


if __name__ == "__main__":
    unittest.main()
