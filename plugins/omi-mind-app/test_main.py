"""Tests for the MIND for Omi app.

The formatting, auth and receipt tests use only the standard library, so the
repository CI (PyYAML only) runs them hermetically. The HTTP-level tests run
when the app's requirements are installed (`pip install -r requirements.txt`).
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mind_entry  # noqa: E402

HAS_DEPS = all(importlib.util.find_spec(name) is not None for name in ("fastapi", "httpx"))

if HAS_DEPS:
    import httpx
    from fastapi.testclient import TestClient

    _SPEC = importlib.util.spec_from_file_location("omi_mind_main", HERE / "main.py")
    assert _SPEC is not None and _SPEC.loader is not None
    main = importlib.util.module_from_spec(_SPEC)
    sys.modules[_SPEC.name] = main
    _SPEC.loader.exec_module(main)

SAMPLE = {
    "id": "memory_abc123",
    "started_at": "2026-11-30T22:34:43.384323+00:00",
    "transcript_segments": [
        {"text": "Let's discuss the project timeline.", "speaker": "SPEAKER_00", "speakerId": 0, "speaker_name": "John", "is_user": False},
        {"text": "Ship the beta Friday.", "speaker": "SPEAKER_01", "speakerId": 1, "is_user": True},
    ],
    "structured": {
        "title": "Project Timeline Discussion",
        "overview": "Agreed to ship the beta on Friday.",
        "category": "work",
        "action_items": [{"description": "Send project proposal by Friday", "completed": False}],
        "events": [],
    },
    "discarded": False,
    "folder_name": "Work",
}

SECRET = "test-webhook-secret"
SETTINGS = mind_entry.Settings(
    mind_api_key="mind_test_key",
    mind_base_url="https://mind.test",
    allowed_uids=frozenset({"uid-1"}),
    webhook_secret=SECRET,
)
AUTH = {"uid": "uid-1", "token": SECRET}


class ConversationToEntryTests(unittest.TestCase):
    def test_builds_summary_actions_and_transcript(self) -> None:
        entry = mind_entry.conversation_to_entry(SAMPLE)
        assert entry is not None
        self.assertEqual(entry["title"], "Project Timeline Discussion")
        self.assertEqual(entry["tags"], ["omi", "work"])
        self.assertEqual(entry["source"], "omi")
        content = entry["content"]
        self.assertIn("Omi conversation on 2026-11-30 22:34 UTC (work).", content)
        self.assertIn("Summary:\nAgreed to ship the beta on Friday.", content)
        self.assertIn("- [ ] Send project proposal by Friday", content)
        self.assertIn("John: Let's discuss the project timeline.", content)
        self.assertIn("Me: Ship the beta Friday.", content)
        self.assertIn("Omi conversation id: memory_abc123", content)

    def test_converts_offsets_to_utc(self) -> None:
        self.assertEqual(mind_entry.utc_label("2026-11-30T17:34:00-05:00"), " on 2026-11-30 22:34 UTC")
        self.assertEqual(mind_entry.utc_label("2026-11-30T22:34:00Z"), " on 2026-11-30 22:34 UTC")
        self.assertEqual(mind_entry.utc_label("2026-11-30T22:34:00"), " on 2026-11-30 22:34 UTC")
        self.assertEqual(mind_entry.utc_label("not a date"), "")
        self.assertEqual(mind_entry.utc_label("0001-01-01T00:00:00+05:00"), "")

    def test_skips_discarded_empty_and_malformed(self) -> None:
        self.assertIsNone(mind_entry.conversation_to_entry({**SAMPLE, "discarded": True}))
        self.assertIsNone(mind_entry.conversation_to_entry({"transcript_segments": [], "structured": {}}))
        self.assertIsNone(mind_entry.conversation_to_entry(["not", "a", "dict"]))
        self.assertIsNone(mind_entry.conversation_to_entry({"transcript_segments": "nope", "structured": None}))

    def test_keeps_action_only_conversations(self) -> None:
        entry = mind_entry.conversation_to_entry({"structured": {"action_items": [{"description": "Call the dentist"}]}})
        assert entry is not None
        self.assertIn("- [ ] Call the dentist", entry["content"])

    def test_titles_from_transcript_and_truncates(self) -> None:
        entry = mind_entry.conversation_to_entry({"transcript_segments": [{"text": "word " * 10_000, "is_user": True}]})
        assert entry is not None
        self.assertEqual(entry["title"], "word word word word word word word word word word")
        self.assertIn("[transcript truncated]", entry["content"])
        transcript = entry["content"].split("Transcript:\n", 1)[1]
        self.assertLessEqual(len(transcript), mind_entry.MAX_TRANSCRIPT_CHARS)


class SettingsAndReceiptTests(unittest.TestCase):
    def test_requires_secret_and_checks_token(self) -> None:
        self.assertTrue(SETTINGS.configured)
        self.assertTrue(SETTINGS.token_ok(SECRET))
        self.assertFalse(SETTINGS.token_ok("wrong"))
        self.assertFalse(SETTINGS.token_ok(""))
        no_secret = mind_entry.Settings("mind_k", "https://mind.test", frozenset({"uid-1"}))
        self.assertFalse(no_secret.configured)
        self.assertFalse(no_secret.token_ok(""))
        self.assertFalse(mind_entry.Settings("", "https://mind.test", frozenset({"uid-1"}), SECRET).configured)
        # Any non-empty key counts, so a future key-format change can't silently turn the server into a 503.
        self.assertTrue(mind_entry.Settings("other-format-key", "https://mind.test", frozenset({"uid-1"}), SECRET).configured)

    def test_non_ascii_uid_is_rejected_not_raised(self) -> None:
        self.assertFalse(SETTINGS.allows("üid-1"))
        self.assertFalse(SETTINGS.token_ok("sécret"))

    def test_empty_base_url_falls_back_and_blank_is_unconfigured(self) -> None:
        env = {"MIND_API_KEY": "mind_k", "MIND_BASE_URL": " ", "OMI_ALLOWED_UIDS": "a", "OMI_WEBHOOK_SECRET": "s"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(mind_entry.Settings.from_env().mind_base_url, "https://m-i-n-d.ai")
        self.assertFalse(mind_entry.Settings("mind_k", "", frozenset({"a"}), "s").configured)

    def test_from_env_normalizes_base_url(self) -> None:
        env = {"MIND_API_KEY": " mind_k ", "MIND_BASE_URL": "https://mind.test/ ", "OMI_ALLOWED_UIDS": "a, b,", "OMI_WEBHOOK_SECRET": "s"}
        with mock.patch.dict(os.environ, env, clear=True):
            s = mind_entry.Settings.from_env()
        self.assertEqual((s.mind_api_key, s.mind_base_url, s.allowed_uids, s.webhook_secret), ("mind_k", "https://mind.test", frozenset({"a", "b"}), "s"))

    def test_receipt_cache_is_bounded(self) -> None:
        cache = mind_entry.ReceiptCache(size=2)
        cache.put("a", "1")
        cache.put("b", "2")
        cache.put("c", "3")
        self.assertIsNone(cache.get("a"))
        self.assertEqual((cache.get("b"), cache.get("c")), ("2", "3"))

    def test_delivery_key_prefers_omi_idempotency_header(self) -> None:
        entry = {"title": "t", "content": "c"}
        self.assertEqual(mind_entry.delivery_key("u", "k1", entry), "u:hdr:k1")
        long_a, long_b = "k" * 300 + "a", "k" * 300 + "b"
        self.assertNotEqual(mind_entry.delivery_key("u", long_a, entry), mind_entry.delivery_key("u", long_b, entry))
        self.assertNotEqual(mind_entry.delivery_key("u", "", {**entry, "tags": ["omi"]}), mind_entry.delivery_key("u", "", {**entry, "tags": ["omi", "work"]}))
        self.assertEqual(mind_entry.delivery_key("u", "", entry), mind_entry.delivery_key("u", " ", entry))
        self.assertNotEqual(mind_entry.delivery_key("u", "", entry), mind_entry.delivery_key("u", "", {"title": "t", "content": "d"}))

    def test_entry_id_from_response_rejects_unexpected_bodies(self) -> None:
        self.assertEqual(mind_entry.entry_id_from_response({"entry_id": "e1"}), "e1")
        self.assertEqual(mind_entry.entry_id_from_response({"id": 7}), "7")
        for bad in ([], "x", None, {}, {"entry_id": ""}, {"entry_id": True}, {"entry_id": {"a": 1}}):
            with self.assertRaises(ValueError):
                mind_entry.entry_id_from_response(bad)


@unittest.skipUnless(HAS_DEPS, "pip install -r requirements.txt for the HTTP tests")
class WebhookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(main.create_app(SETTINGS))

    def test_setup_status_reflects_allowlist(self) -> None:
        self.assertEqual(self.client.get("/setup/status", params={"uid": "uid-1"}).json(), {"is_setup_completed": True})
        self.assertEqual(self.client.get("/setup/status", params={"uid": "other"}).json(), {"is_setup_completed": False})

    def test_rejects_missing_or_wrong_token(self) -> None:
        with mock.patch.object(main, "save_entry", mock.AsyncMock()) as save:
            self.assertEqual(self.client.post("/webhook/memory", params={"uid": "uid-1"}, json=SAMPLE).status_code, 401)
            self.assertEqual(self.client.post("/webhook/memory", params={"uid": "uid-1", "token": "nope"}, json=SAMPLE).status_code, 401)
        save.assert_not_awaited()

    def test_saves_conversation_to_mind(self) -> None:
        with mock.patch.object(main, "save_entry", mock.AsyncMock(return_value="e1")) as save:
            response = self.client.post("/webhook/memory", params=AUTH, json=SAMPLE)
        self.assertEqual(response.json(), {"status": "saved", "entry_id": "e1"})
        entry = save.await_args.args[1]
        self.assertEqual(entry["title"], "Project Timeline Discussion")

    def test_retried_delivery_does_not_duplicate(self) -> None:
        headers = {"X-Omi-Idempotency-Key": "delivery-1"}
        with mock.patch.object(main, "save_entry", mock.AsyncMock(return_value="e1")) as save:
            first = self.client.post("/webhook/memory", params=AUTH, json=SAMPLE, headers=headers).json()
            second = self.client.post("/webhook/memory", params=AUTH, json=SAMPLE, headers=headers).json()
            third = self.client.post("/webhook/memory", params=AUTH, json=SAMPLE).json()
            fourth = self.client.post("/webhook/memory", params=AUTH, json=SAMPLE).json()
        self.assertEqual(first, {"status": "saved", "entry_id": "e1"})
        self.assertEqual(second, {"status": "saved", "entry_id": "e1", "duplicate": True})
        self.assertTrue(fourth.get("duplicate"))
        self.assertFalse(third.get("duplicate", False))
        self.assertEqual(save.await_count, 2)

    def test_retry_with_real_omi_idempotency_header(self) -> None:
        # Omi's backend (utils/webhooks.py) sends Idempotency-Key on every delivery.
        first_body = dict(SAMPLE, structured=dict(SAMPLE["structured"], title="First"))
        retry_body = dict(SAMPLE, structured=dict(SAMPLE["structured"], title="First, edited"))
        headers = {"Idempotency-Key": "omi-delivery-7"}
        with mock.patch.object(main, "save_entry", mock.AsyncMock(return_value="e7")) as save:
            first = self.client.post("/webhook/memory", params=AUTH, json=first_body, headers=headers).json()
            second = self.client.post("/webhook/memory", params=AUTH, json=retry_body, headers=headers).json()
        self.assertEqual(first, {"status": "saved", "entry_id": "e7"})
        self.assertEqual(second, {"status": "saved", "entry_id": "e7", "duplicate": True})
        self.assertEqual(save.await_count, 1)

    def test_failed_save_is_retried(self) -> None:
        request = httpx.Request("POST", "https://mind.test/developer/v1/entries")
        with mock.patch.object(main, "save_entry", mock.AsyncMock(side_effect=[httpx.ConnectError("down", request=request), "e2"])) as save:
            self.assertEqual(self.client.post("/webhook/memory", params=AUTH, json=SAMPLE).status_code, 502)
            self.assertEqual(self.client.post("/webhook/memory", params=AUTH, json=SAMPLE).json(), {"status": "saved", "entry_id": "e2"})
        self.assertEqual(save.await_count, 2)

    def test_rejects_oversized_body(self) -> None:
        big = b'{"pad": "' + b"x" * (mind_entry.MAX_BODY_BYTES + 1) + b'"}'
        with mock.patch.object(main, "save_entry", mock.AsyncMock()) as save:
            response = self.client.post("/webhook/memory", params=AUTH, content=big, headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json(), {"status": "error", "error": "payload_too_large"})
        save.assert_not_awaited()

    def test_ignores_unlisted_uids_and_skips_discarded(self) -> None:
        with mock.patch.object(main, "save_entry", mock.AsyncMock()) as save:
            self.assertEqual(
                self.client.post("/webhook/memory", params={"uid": "stranger", "token": SECRET}, json=SAMPLE).json(),
                {"status": "ignored"},
            )
            self.assertEqual(
                self.client.post("/webhook/memory", params=AUTH, json={**SAMPLE, "discarded": True}).json(),
                {"status": "skipped"},
            )
        save.assert_not_awaited()

    def test_rejects_bad_json_and_reports_mind_errors(self) -> None:
        bad = self.client.post("/webhook/memory", params=AUTH, content=b"{nope", headers={"Content-Type": "application/json"})
        self.assertEqual(bad.status_code, 400)
        request = httpx.Request("POST", "https://mind.test/developer/v1/entries")
        error = httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))
        with mock.patch.object(main, "save_entry", mock.AsyncMock(side_effect=error)):
            response = self.client.post("/webhook/memory", params=AUTH, json=SAMPLE)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error"], "mind_key_rejected")

    def test_non_ascii_uid_gets_normal_rejection(self) -> None:
        response = self.client.post("/webhook/memory", params={"uid": "üid", "token": SECRET}, json=SAMPLE)
        self.assertEqual(response.json(), {"status": "ignored"})
        self.assertEqual(self.client.get("/setup/status", params={"uid": "üid"}).json(), {"is_setup_completed": False})

    def test_unconfigured_server_returns_503(self) -> None:
        client = TestClient(main.create_app(mind_entry.Settings(mind_api_key="", mind_base_url="https://mind.test", allowed_uids=frozenset())))
        self.assertEqual(client.post("/webhook/memory", params=AUTH, json=SAMPLE).status_code, 503)


@unittest.skipUnless(HAS_DEPS, "pip install -r requirements.txt for the HTTP tests")
class SaveEntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_posts_entry_with_api_key(self) -> None:
        seen: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["key"] = request.headers.get("X-API-Key")
            return httpx.Response(200, json={"entry_id": "e9"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            entry_id = await main.save_entry(SETTINGS, {"title": "t", "content": "c", "tags": ["omi"], "source": "omi"}, client)
        self.assertEqual(entry_id, "e9")
        self.assertEqual(seen, {"url": "https://mind.test/developer/v1/entries", "key": "mind_test_key"})

    async def test_unexpected_success_body_is_an_http_error(self) -> None:
        for response in (httpx.Response(200, text="not json"), httpx.Response(200, json=["x"]), httpx.Response(201, json={})):
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r, resp=response: resp)) as client:
                with self.assertRaises(httpx.HTTPError):
                    await main.save_entry(SETTINGS, {"title": "t", "content": "c"}, client)


@unittest.skipUnless(HAS_DEPS and os.environ.get("MIND_E2E_API_KEY"), "set MIND_E2E_API_KEY for the live round trip")
class LiveTests(unittest.TestCase):
    def test_conversation_lands_in_mind(self) -> None:
        key = os.environ["MIND_E2E_API_KEY"]
        base = os.environ.get("MIND_E2E_BASE_URL", "https://m-i-n-d.ai").strip().rstrip("/")
        codeword = f"omi-python-e2e-{int(time.time())}"
        settings = mind_entry.Settings(mind_api_key=key, mind_base_url=base, allowed_uids=frozenset({"uid-live"}), webhook_secret=SECRET)
        client = TestClient(main.create_app(settings))
        convo = {**SAMPLE, "id": codeword, "structured": {**SAMPLE["structured"], "title": f"Omi python e2e {codeword}"}}
        result = client.post("/webhook/memory", params={"uid": "uid-live", "token": SECRET}, json=convo).json()
        self.assertEqual(result["status"], "saved", result)
        found = False
        for _ in range(10):
            r = httpx.get(f"{base}/developer/v1/entries/search", params={"query": codeword, "limit": 3}, headers={"X-API-Key": key}, timeout=20)
            found = any(e.get("entry_id") == result["entry_id"] for e in r.json().get("entries", []))
            if found:
                break
            time.sleep(2)
        self.assertTrue(found)


if __name__ == "__main__":
    unittest.main()
