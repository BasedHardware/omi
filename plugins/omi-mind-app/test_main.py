from __future__ import annotations

import importlib.util
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx
from fastapi.testclient import TestClient

_SPEC = importlib.util.spec_from_file_location("omi_mind_main", Path(__file__).with_name("main.py"))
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

SETTINGS = main.Settings(mind_api_key="mind_test_key", mind_base_url="https://mind.test", allowed_uids=frozenset({"uid-1"}))


class ConversationToEntryTests(unittest.TestCase):
    def test_builds_summary_actions_and_transcript(self) -> None:
        entry = main.conversation_to_entry(SAMPLE)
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

    def test_skips_discarded_empty_and_malformed(self) -> None:
        self.assertIsNone(main.conversation_to_entry({**SAMPLE, "discarded": True}))
        self.assertIsNone(main.conversation_to_entry({"transcript_segments": [], "structured": {}}))
        self.assertIsNone(main.conversation_to_entry(["not", "a", "dict"]))
        self.assertIsNone(main.conversation_to_entry({"transcript_segments": "nope", "structured": None}))

    def test_titles_from_transcript_and_truncates(self) -> None:
        entry = main.conversation_to_entry({"transcript_segments": [{"text": "word " * 10_000, "is_user": True}]})
        assert entry is not None
        self.assertEqual(entry["title"], "word word word word word word word word word word")
        self.assertIn("[transcript truncated]", entry["content"])


class WebhookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(main.create_app(SETTINGS))

    def test_setup_status_reflects_allowlist(self) -> None:
        self.assertEqual(self.client.get("/setup/status", params={"uid": "uid-1"}).json(), {"is_setup_completed": True})
        self.assertEqual(self.client.get("/setup/status", params={"uid": "other"}).json(), {"is_setup_completed": False})

    def test_saves_conversation_to_mind(self) -> None:
        with mock.patch.object(main, "save_entry", mock.AsyncMock(return_value="e1")) as save:
            response = self.client.post("/webhook/memory", params={"uid": "uid-1"}, json=SAMPLE)
        self.assertEqual(response.json(), {"status": "saved", "entry_id": "e1"})
        entry = save.await_args.args[1]
        self.assertEqual(entry["title"], "Project Timeline Discussion")

    def test_ignores_unlisted_uids_and_skips_discarded(self) -> None:
        with mock.patch.object(main, "save_entry", mock.AsyncMock()) as save:
            self.assertEqual(self.client.post("/webhook/memory", params={"uid": "stranger"}, json=SAMPLE).json(), {"status": "ignored"})
            self.assertEqual(
                self.client.post("/webhook/memory", params={"uid": "uid-1"}, json={**SAMPLE, "discarded": True}).json(),
                {"status": "skipped"},
            )
        save.assert_not_awaited()

    def test_rejects_bad_json_and_reports_mind_errors(self) -> None:
        bad = self.client.post("/webhook/memory", params={"uid": "uid-1"}, content=b"{nope", headers={"Content-Type": "application/json"})
        self.assertEqual(bad.status_code, 400)
        request = httpx.Request("POST", "https://mind.test/developer/v1/entries")
        error = httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))
        with mock.patch.object(main, "save_entry", mock.AsyncMock(side_effect=error)):
            response = self.client.post("/webhook/memory", params={"uid": "uid-1"}, json=SAMPLE)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error"], "mind_key_rejected")

    def test_unconfigured_server_returns_503(self) -> None:
        client = TestClient(main.create_app(main.Settings(mind_api_key="", mind_base_url="https://mind.test", allowed_uids=frozenset())))
        self.assertEqual(client.post("/webhook/memory", params={"uid": "uid-1"}, json=SAMPLE).status_code, 503)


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


@unittest.skipUnless(os.environ.get("MIND_E2E_API_KEY"), "set MIND_E2E_API_KEY for the live round trip")
class LiveTests(unittest.TestCase):
    def test_conversation_lands_in_mind(self) -> None:
        key = os.environ["MIND_E2E_API_KEY"]
        base = os.environ.get("MIND_E2E_BASE_URL", "https://m-i-n-d.ai")
        codeword = f"omi-python-e2e-{int(time.time())}"
        client = TestClient(main.create_app(main.Settings(mind_api_key=key, mind_base_url=base, allowed_uids=frozenset({"uid-live"}))))
        convo = {**SAMPLE, "id": codeword, "structured": {**SAMPLE["structured"], "title": f"Omi python e2e {codeword}"}}
        result = client.post("/webhook/memory", params={"uid": "uid-live"}, json=convo).json()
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
