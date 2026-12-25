"""What /notion-crm answers Omi, and what it sends to Notion, against real FastAPI and Redis commands.

Run with scripts/run-plugin-credential-store-tests.sh.
"""

import copy
from datetime import datetime, timedelta, timezone
import os
import sys
import unittest
from unittest import mock

import fakeredis
from fastapi import FastAPI
from fastapi.testclient import TestClient
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from oauth import client, conversation_created

UID = "user-1"
DATABASE = {
    "id": "db-1",
    "properties": {name: {"name": name, "type": kind} for name, kind in conversation_created.DATABASE_FIELDS.items()},
}


class FakeNotion:
    """The Notion calls the plugin makes. `fail` maps a call to the answers it gives first."""

    def __init__(self):
        self.pages = []
        self.calls = []
        self.fail = {}
        self.schema = copy.deepcopy(DATABASE)

    def get(self, url, **_kwargs):
        return self.answer("database", self.schema)

    def post(self, url, json=None, **_kwargs):
        if url.endswith("/oauth/token"):
            return self.answer("token", {"access_token": "new-key"})
        if url.endswith("/search"):
            return self.answer("search", {"results": [self.schema]})
        if url.endswith("/query"):
            return self.answer("query", lambda: {"results": self.matching(json["filter"]["and"])})
        return self.answer("page", lambda: self.save(json))

    def save(self, page):
        self.pages.append({**page, "id": f"page-{len(self.pages)}"})
        return self.pages[-1]

    def matching(self, conditions):
        title, duration = conditions[1]["title"]["starts_with"], conditions[2]["number"]["equals"]
        return [
            page
            for page in self.pages
            if page["properties"]["Title"]["title"][0]["text"]["content"].startswith(title)
            and page["properties"]["Duration (seconds)"]["number"] == duration
        ]

    def answer(self, call, body):
        self.calls.append(call)
        failure = self.fail[call].pop(0) if self.fail.get(call) else None
        response = mock.Mock(status_code=200)
        if failure == "lost answer":
            body()
            raise requests.ReadTimeout()
        if isinstance(failure, Exception):
            raise failure
        if failure:
            response.status_code = failure
            response.json.return_value = {"code": "sample_code", "message": "sample"}
        else:
            response.json.return_value = body() if callable(body) else body
        return response


class FakeFirestore:
    """The one document the plugin writes its status to."""

    def __init__(self):
        self.path = []
        self.docs = {}
        self.fail = False

    def collection(self, name):
        self.path.append(name)
        return self

    document = collection

    def set(self, data, merge):
        path, self.path = "/".join(self.path), []
        if self.fail:
            raise RuntimeError("sample")
        self.docs[path] = {**(self.docs.get(path, {}) if merge else {}), **data}


class DeliveryTestCase(unittest.TestCase):
    def setUp(self):
        self.notion = FakeNotion()
        self.redis = fakeredis.FakeRedis()
        self.firestore = FakeFirestore()
        for patcher in (
            mock.patch.dict(os.environ, {"PLUGIN_CREDENTIAL_STORE": "redis"}),
            mock.patch.object(db, "r", self.redis),
            mock.patch.object(db, "_get_firestore", lambda: self.firestore),
            mock.patch.object(requests, "get", self.notion.get),
            mock.patch.object(requests, "post", self.notion.post),
            mock.patch("builtins.print"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        app = FastAPI()
        app.include_router(conversation_created.router)
        self.http = TestClient(app)
        db.store_notion_crm_api_key(UID, "key-1")
        db.store_notion_database_id(UID, "db-1")

    def status(self):
        """The words of the existing status: users/{uid}/integrations/notion_crm as Omi reads it."""
        stored = self.firestore.docs.get(f"users/{UID}/integrations/notion_crm", {})
        if stored.get("connected"):
            return "Connected"
        return "Needs attention" if stored.get("reauth_required") else "Not connected"

    def deliver(self, conversation="c1", title="Weekly sync", overview="Sample"):
        started = datetime(2026, 1, 1, tzinfo=timezone.utc)
        return self.http.post(
            "/notion-crm",
            params={"uid": UID},
            headers={"X-Omi-Idempotency-Key": f"key-{conversation}"},
            json={
                "id": conversation,
                "created_at": started.isoformat(),
                "started_at": started.isoformat(),
                "finished_at": (started + timedelta(minutes=5)).isoformat(),
                "structured": {"title": title, "overview": overview, "category": "work"},
            },
        )


class AnswerTests(DeliveryTestCase):
    def test_a_saved_conversation(self):
        answer = self.deliver()
        self.assertEqual((answer.status_code, answer.json()["message"]), (200, ""))
        self.assertEqual(self.notion.pages[0]["properties"]["Category"]["select"]["name"], "work")

    def test_a_temporary_failure_is_answered_so_that_omi_tries_again(self):
        failures = (429, 500, 503, 529, requests.ConnectTimeout())
        for call in ("database", "page"):
            for number, failure in enumerate(failures):
                with self.subTest(call=call, failure=failure):
                    self.notion.pages.clear()
                    self.notion.fail = {call: [failure]}
                    self.assertEqual(self.deliver(f"{call}-{number}").status_code, 503)
                    self.assertEqual(self.deliver(f"{call}-{number}").status_code, 200)
                    self.assertEqual(len(self.notion.pages), 1)

    def test_a_lost_database_is_not_tried_again_and_does_not_count_against_the_app(self):
        for failure in (401, 403, 404):
            for call in ("database", "page"):
                self.notion.fail = {call: [failure]}
                self.assertEqual(self.deliver(f"{call}-{failure}").status_code, 200)
        self.assertEqual(self.notion.pages, [])

    def test_a_changed_database_is_treated_like_a_lost_one(self):
        self.notion.schema["properties"]["Category"]["type"] = "multi_select"
        self.assertEqual(self.deliver().status_code, 200)
        del self.notion.schema["properties"]["Category"]
        self.assertEqual(self.deliver("c2").status_code, 200)
        self.assertNotIn("page", self.notion.calls)

    def test_a_mistake_of_ours_is_reported_and_not_tried_again(self):
        self.notion.fail = {"page": [400]}
        self.assertEqual(self.deliver().status_code, 422)


class SavedOnceTests(DeliveryTestCase):
    def test_a_repeated_delivery(self):
        self.deliver()
        self.assertEqual(self.deliver().status_code, 200)
        self.assertEqual(len(self.notion.pages), 1)

    def test_an_answer_that_got_lost_after_notion_saved(self):
        self.notion.fail = {"page": ["lost answer"]}
        self.assertEqual(self.deliver().status_code, 503)
        self.notion.fail = {"query": [503]}
        self.assertEqual(self.deliver().status_code, 503)
        self.assertEqual(self.deliver().status_code, 200)
        self.assertEqual(len(self.notion.pages), 1)

    def test_two_conversations_with_one_title_are_both_saved(self):
        self.deliver("c1")
        self.deliver("c2")
        self.assertEqual(len(self.notion.pages), 2)

    def test_a_redis_outage_still_saves(self):
        broken = mock.Mock(side_effect=db.redis.exceptions.ConnectionError())
        with mock.patch.object(self.redis, "execute_command", broken), mock.patch.object(
            self.redis, "pipeline", broken
        ), mock.patch.object(conversation_created, "get_notion_crm_api_key", return_value="key-1"), mock.patch.object(
            conversation_created, "get_notion_database_id", return_value="db-1"
        ):
            self.assertEqual(self.deliver().status_code, 200)
            self.notion.fail = {"database": [404]}
            self.assertEqual(self.deliver("c2").status_code, 200)
        self.assertEqual(len(self.notion.pages), 1)

    def lose_answer(self, conversation, saved, **words):
        self.notion.fail = {"page": ["lost answer" if saved else 503]}
        self.assertEqual(self.deliver(conversation, **words).status_code, 503)

    def titles_and_summaries(self):
        return [
            (page["properties"]["Title"]["title"][0]["text"]["content"], page["properties"]["Overview"]["rich_text"][0]["text"]["content"])
            for page in self.notion.pages
        ]

    def test_another_conversation_with_the_same_title_and_length_is_not_mistaken_for_this_one(self):
        self.lose_answer("c1", saved=False, title="Standup", overview="Monday")
        self.deliver("c2", title="Standup", overview="Tuesday")
        self.assertEqual(self.deliver("c1", title="Standup", overview="Monday").status_code, 200)
        self.assertEqual(self.titles_and_summaries(), [("Standup", "Tuesday"), ("Standup", "Monday")])

    def test_two_conversations_that_read_the_same_are_two_pages(self):
        for first_saved, second in ((False, "answered"), (False, "lost"), (True, "lost")):
            with self.subTest(first_saved=first_saved, second=second):
                self.redis.zremrangebyrank(f"notion_crm_deliveries:{UID}", 0, -1)
                self.notion.pages.clear()
                self.lose_answer("c1", saved=first_saved)
                if second == "lost":
                    self.lose_answer("c2", saved=True)
                    self.notion.fail = {}
                for conversation in ("c2", "c1", "c1", "c2"):
                    self.assertEqual(self.deliver(conversation).status_code, 200)
                self.assertEqual(len(self.notion.pages), 2)

    def test_a_long_summary_is_recognised_again(self):
        words = "word " * 60_000
        self.lose_answer("c1", saved=True, overview=words)
        self.assertEqual(self.deliver("c1", overview=words).status_code, 200)
        self.assertEqual(len(self.notion.pages), 1)


class StopTests(DeliveryTestCase):
    def reconnect(self):
        with mock.patch.object(client.client, "consume_state_token", return_value=UID):
            answer = self.http.get("/auth/notion/callback", params={"state": "s", "code": "c"})
        self.assertEqual(answer.status_code, 200)

    def lose_database(self, conversations, status=404):
        self.notion.fail = {"database": [status] * 99}
        for conversation in conversations:
            self.assertEqual(self.deliver(conversation).status_code, 200)

    def test_works_lost_stopped_reconnected_works(self):
        self.deliver("before")
        self.assertEqual(len(self.notion.pages), 1)
        self.assertEqual(self.status(), "Connected")

        self.lose_database(["l1", "l2", "l3", "l4"])
        self.assertFalse(db.notion_saves_stopped(UID))
        self.assertEqual(self.status(), "Connected")
        self.lose_database(["l5"])
        self.assertTrue(db.notion_saves_stopped(UID))
        self.assertEqual(self.status(), "Needs attention")

        self.notion.calls.clear()
        for conversation in ("s1", "s2", "s2"):
            self.assertEqual(self.deliver(conversation).status_code, 200)
        self.assertEqual(self.notion.calls, [])
        self.assertEqual(self.redis.scard(f"notion_crm_skipped:{UID}"), 2)

        self.notion.fail = {}
        self.reconnect()
        self.assertFalse(db.notion_saves_stopped(UID))
        self.assertFalse(self.redis.exists(f"notion_crm_skipped:{UID}"))
        self.assertEqual(self.status(), "Connected")
        self.deliver("after")
        self.assertEqual(len(self.notion.pages), 2)

    def test_a_reconnect_while_the_status_is_written_wins(self):
        self.lose_database("abcd")
        write = self.firestore.set

        def reconnect_then_write(data, merge):
            path = list(self.firestore.path)
            self.firestore.set, self.firestore.path = write, []
            self.notion.fail = {}
            self.reconnect()
            self.firestore.path = path
            write(data, merge)

        self.firestore.set = reconnect_then_write
        self.deliver("e")
        self.assertEqual(self.status(), "Connected")

    def test_a_status_that_cannot_be_stored_does_not_change_the_answer(self):
        self.firestore.fail = True
        self.assertEqual(self.deliver("saved").status_code, 200)
        self.lose_database("abcde")
        self.assertEqual(self.status(), "Not connected")
        self.firestore.fail = False
        self.deliver("f")
        self.assertEqual(self.status(), "Needs attention")

    def test_a_stop_that_a_reconnect_could_not_clear_ends_by_itself(self):
        self.lose_database("abcde")
        self.redis.expire(f"notion_crm_refused:{UID}", 60)
        self.notion.fail = {}
        with mock.patch.object(self.redis, "delete", side_effect=db.redis.exceptions.ConnectionError()):
            self.reconnect()
        self.deliver("skipped")
        self.assertEqual(self.notion.pages, [])
        self.assertLessEqual(self.redis.ttl(f"notion_crm_refused:{UID}"), 60)

        self.redis.delete(f"notion_crm_refused:{UID}")  # its time is over
        self.deliver("after")
        self.assertEqual(len(self.notion.pages), 1)
        self.assertEqual(self.status(), "Connected")

    def test_every_refusal_that_needs_the_person_counts(self):
        self.lose_database(["a", "b"], 401)
        self.lose_database(["c", "d"], 403)
        self.notion.fail = {"page": [404]}
        self.deliver("e")
        self.assertTrue(db.notion_saves_stopped(UID))

    def test_one_conversation_delivered_many_times_counts_once(self):
        self.lose_database(["same"] * 20)
        self.assertFalse(db.notion_saves_stopped(UID))

    def test_a_success_in_between_starts_the_count_again(self):
        self.lose_database(["a", "b", "c", "d"])
        self.notion.fail = {}
        self.deliver("e")
        self.lose_database(["f", "g", "h", "i"])
        self.assertFalse(db.notion_saves_stopped(UID))

    def test_temporary_errors_and_our_own_mistakes_never_count(self):
        for number, failure in enumerate([429, 500, 503, requests.ReadTimeout(), 400] * 4):
            self.notion.fail = {"database": [failure]}
            self.deliver(f"c{number}")
        self.assertFalse(db.notion_saves_stopped(UID))
        self.assertFalse(self.redis.exists(f"notion_crm_refused:{UID}"))

    def test_another_person_is_not_stopped(self):
        self.lose_database("abcde")
        self.assertFalse(db.notion_saves_stopped("user-2"))


class ZapierHookRecordTests(DeliveryTestCase):
    def test_a_hook_is_remembered_for_one_delivery_without_its_address(self):
        db.mark_zapier_hook_delivered(UID, "key-1", "https://hooks.zapier.com/a")
        self.assertTrue(db.is_zapier_hook_delivered(UID, "key-1", "https://hooks.zapier.com/a"))
        self.assertFalse(db.is_zapier_hook_delivered(UID, "key-1", "https://hooks.zapier.com/b"))
        self.assertFalse(db.is_zapier_hook_delivered(UID, "key-2", "https://hooks.zapier.com/a"))
        self.assertNotIn(b"hooks.zapier.com", b"".join(self.redis.zrange(f"zapier_delivered:{UID}", 0, -1)))

    def test_what_is_remembered_about_deliveries_ends_after_seven_days(self):
        record = f"zapier_delivered:{UID}"
        self.redis.zadd(record, {"old": 1})
        db.mark_zapier_hook_delivered(UID, "key-1", "https://hooks.zapier.com/a")
        self.assertEqual(self.redis.zcard(record), 1)
        self.assertGreater(self.redis.ttl(record), 0)


if __name__ == "__main__":
    unittest.main()
