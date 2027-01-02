"""What /notion-crm answers Omi, and what it sends to Notion, against real FastAPI and Redis commands.

Run with scripts/run-plugin-credential-store-tests.sh.
"""

import copy
from datetime import datetime, timedelta, timezone
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest import mock

import fakeredis
from fastapi import FastAPI
from fastapi.testclient import TestClient
import requests

_plugins_dir = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_plugins_dir), str(_plugins_dir.parent)]

from test_db_credential_store import FakeDocRef, FakeFirestore
import db
from backend.testing.plugin_transport_test_keys import config_for
from backend.utils.plugin_transport import PluginTransport
from oauth import client, conversation_created, notion_crm_auth

UID = "user-1"
TRANSPORT = PluginTransport("notion-crm", "https://plugins.example.test")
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


class DeliveryTestCase(unittest.TestCase):
    def setUp(self):
        self.notion = FakeNotion()
        self.server = fakeredis.FakeServer()
        self.redis = fakeredis.FakeRedis(server=self.server)
        for patcher in (
            mock.patch.dict(os.environ, {"PLUGIN_CREDENTIAL_STORE": "redis", **config_for()}),
            mock.patch.object(client.client, "oauth_client_secret", "test-client-secret"),
            mock.patch.object(db, "r", self.redis),
            mock.patch.object(requests, "get", self.notion.get),
            mock.patch.object(requests, "post", self.notion.post),
            mock.patch("builtins.print"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        app = FastAPI()
        app.include_router(conversation_created.router)
        self.http = TestClient(app, base_url=TRANSPORT.base_url)
        self.addCleanup(self.http.close)
        db.store_notion_crm_connection(UID, "key-1", "db-1")

    def reconnect(self):
        url = TRANSPORT.setup_url(TRANSPORT.base_url + "/setup-notion-crm", UID)
        with mock.patch.object(client.client, "auth_url", "https://notion.example.test/start?client_id=c"):
            page = self.http.get(url)
        href = page.text.split('<a href="')[1].split('"')[0].replace("&amp;", "&")
        state = parse_qs(urlsplit(href).query)["state"][0]
        answer = self.http.get("/auth/notion/callback", params={"state": state, "code": "c"})
        self.assertEqual(answer.status_code, 200)
        return answer

    def deliver(self, conversation="c1", title="Weekly sync", overview="Sample"):
        started = datetime(2026, 1, 1, tzinfo=timezone.utc)
        payload = {
            "id": conversation,
            "created_at": started.isoformat(),
            "started_at": started.isoformat(),
            "finished_at": (started + timedelta(minutes=5)).isoformat(),
            "structured": {"title": title, "overview": overview, "category": "work"},
        }
        return self.post_signed(payload, f"key-{conversation}")

    def post_signed(self, payload, key=None):
        url = TRANSPORT.base_url + "/notion-crm?uid=" + UID
        headers = TRANSPORT.delivery_headers(UID, url, payload, idempotency_key=key)
        if key:
            headers["X-Omi-Idempotency-Key"] = key
        return self.http.post(url, headers=headers, json=payload)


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

    def test_a_redis_outage_before_the_credential_is_spent_is_tried_again(self):
        broken = mock.Mock(side_effect=db.redis.exceptions.ConnectionError())
        with mock.patch.object(self.redis, "execute_command", broken):
            self.assertEqual(self.deliver().status_code, 503)
        self.assertEqual(self.notion.pages, [])
        self.assertEqual(self.deliver().status_code, 200)
        self.assertEqual(len(self.notion.pages), 1)

    def test_a_redis_outage_after_the_credential_is_spent_still_saves(self):
        broken = mock.Mock(side_effect=db.redis.exceptions.ConnectionError())
        with mock.patch.object(self.redis, "execute_command", broken), mock.patch.object(
            self.redis, "pipeline", broken
        ), mock.patch.object(
            conversation_created, "get_notion_crm_connection", return_value=("key-1", "db-1", "")
        ), mock.patch.object(
            notion_crm_auth, "_consume_nonce"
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


class ReconnectTests(DeliveryTestCase):
    def setUp(self):
        super().setUp()
        self.fs = FakeFirestore()
        for patcher in (
            mock.patch.dict(os.environ, PLUGIN_CREDENTIAL_STORE="dual"),
            mock.patch.object(db, "_get_firestore", return_value=self.fs),
            mock.patch.object(db, "_run_transaction", self.fs.run),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        db.sync_user_credentials(UID)
        self.notion.schema["id"] = "new-database"

    def signed_delivery(self, conversation="c1"):
        payload = {"id": conversation, "created_at": "2026-01-01T00:00:00Z", "structured": {"title": "Test"}}
        return self.post_signed(payload)

    def check_delivery(self, key, database, conversation="c1"):
        with mock.patch.object(requests, "post", wraps=self.notion.post) as post:
            self.assertEqual(self.signed_delivery(conversation).status_code, 200)
        self.assertIsNotNone(post.call_args, "delivery was acknowledged without saving")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer " + key)
        self.assertEqual(self.notion.pages[-1]["parent"]["database_id"], database)

    def test_committed_reconnect_survives_mirror_failure_and_next_delivery_repairs_it(self):
        with mock.patch.object(db, "_mirror", side_effect=db.redis.exceptions.ConnectionError()), mock.patch.object(
            db, "_log"
        ) as events:
            self.assertIn("Notion is connected", self.reconnect().text)
            events.assert_any_call("notion_mirror_deferred", "redis_error")
            self.assertEqual(db.mirror_status(UID, self.fs.data(UID)), "stale")
        self.check_delivery("new-key", "new-database")
        self.assertEqual(db.mirror_status(UID, self.fs.data(UID)), "ok")

    def test_delivery_uses_committed_pair_even_while_mirror_writes_still_fail(self):
        with mock.patch.object(db, "_mirror", side_effect=db.redis.exceptions.ConnectionError()):
            self.assertIn("Notion is connected", self.reconnect().text)
            self.check_delivery("new-key", "new-database")

    def stop_saves(self):
        for i in range(db.NOTION_REFUSALS_BEFORE_STOP):
            db.count_notion_refusal(UID, str(i))
        self.assertTrue(db.notion_saves_stopped(UID))

    def test_redis_goes_down_immediately_after_commit(self):
        self.stop_saves()

        def commit_then_disconnect(client, fn):
            result = self.fs.run(client, fn)
            self.server.connected = False
            return result

        with mock.patch.object(db, "_run_transaction", commit_then_disconnect):
            self.assertIn("Notion is connected", self.reconnect().text)
            self.assertFalse(self.server.connected)
        self.server.connected = True
        self.check_delivery("new-key", "new-database")

    def test_reconnect_starts_a_new_count_even_when_the_pair_is_unchanged(self):
        self.reconnect()
        for attempt in range(2):
            self.notion.fail = {"database": [404] * db.NOTION_REFUSALS_BEFORE_STOP}
            for i in range(db.NOTION_REFUSALS_BEFORE_STOP):
                self.assertEqual(self.signed_delivery(f"{attempt}-{i}").status_code, 200)
            self.assertEqual(self.notion.fail["database"], [])
            self.notion.calls.clear()
            self.assertEqual(self.signed_delivery("skipped").status_code, 200)
            self.assertEqual(self.notion.calls, [])
            with mock.patch.object(self.redis, "delete", side_effect=db.redis.exceptions.ConnectionError()):
                self.assertIn("Notion is connected", self.reconnect().text)
        self.check_delivery("new-key", "new-database")

    def test_refused_reconnect_does_not_restart_saves_to_the_old_database(self):
        self.stop_saves()
        self.fs.fail_commits = True
        self.assertIn("400006", self.reconnect().text)
        self.fs.fail_commits = False
        self.notion.calls.clear()
        self.assertEqual(self.signed_delivery().status_code, 200)
        self.assertEqual(self.notion.calls, [])
        self.assertTrue(db.notion_saves_stopped(UID))

    def reconnect_without_mirror(self):
        with mock.patch.object(db, "_mirror", side_effect=db.redis.exceptions.ConnectionError()):
            self.assertIn("Notion is connected", self.reconnect().text)
        self.assertEqual(db.mirror_status(UID, self.fs.data(UID)), "stale")
        self.notion.calls.clear()

    def check_retry_without_sending(self):
        response = self.signed_delivery()
        self.assertEqual((response.status_code, self.notion.calls), (503, []))

    def test_lost_copy_and_unreadable_firestore(self):
        self.reconnect_without_mirror()
        self.fs.fail_reads = True
        self.check_retry_without_sending()
        self.fs.fail_reads = False
        self.check_delivery("new-key", "new-database")

    def test_lost_copy_and_refused_repair_commit(self):
        self.reconnect_without_mirror()
        self.fs.fail_commits = True
        self.check_retry_without_sending()
        self.fs.fail_commits = False
        self.check_delivery("new-key", "new-database")

    def test_lost_copy_and_only_first_read_fails(self):
        self.reconnect_without_mirror()
        read = FakeDocRef.get
        failures = [True]

        def fail_once(ref, transaction=None):
            if failures:
                failures.pop()
                raise RuntimeError("unavailable")
            return read(ref, transaction)

        with mock.patch.object(FakeDocRef, "get", fail_once):
            self.check_retry_without_sending()
            self.check_delivery("new-key", "new-database")

    def test_reconnect_between_credential_lookup_and_send(self):
        def reconnect_after_lookup(uid, *args):
            db.store_notion_crm_connection(uid, "new-key", "new-database")
            return False

        with mock.patch.object(conversation_created, "notion_saves_stopped", reconnect_after_lookup), mock.patch.object(
            db, "_load_state", wraps=db._load_state
        ) as read:
            self.check_delivery("key-1", "db-1")
            read.assert_called_once()
        self.check_delivery("new-key", "new-database", "next")

    def test_refused_commit_shows_error_and_preserves_previous_destination(self):
        self.fs.fail_commits = True
        page = self.reconnect()
        self.assertIn("400006", page.text)
        self.assertIn("Open Notion setup from the Omi app again", page.text)
        self.assertNotIn("Connect with Notion", page.text)
        self.assertNotIn("Notion is connected", page.text)
        self.fs.fail_commits = False
        self.check_delivery("key-1", "db-1")


class StopTests(DeliveryTestCase):
    def lose_database(self, conversations, status=404):
        self.notion.fail = {"database": [status] * 99}
        for conversation in conversations:
            self.assertEqual(self.deliver(conversation).status_code, 200)

    def test_works_lost_stopped_reconnected_works(self):
        self.deliver("before")
        self.assertEqual(len(self.notion.pages), 1)

        self.lose_database(["l1", "l2", "l3", "l4"])
        self.assertFalse(db.notion_saves_stopped(UID))
        self.lose_database(["l5"])
        self.assertTrue(db.notion_saves_stopped(UID))

        self.notion.calls.clear()
        for conversation in ("s1", "s2", "s2"):
            self.assertEqual(self.deliver(conversation).status_code, 200)
        self.assertEqual(self.notion.calls, [])
        self.assertEqual(self.redis.scard(f"notion_crm_skipped:{UID}"), 2)

        self.notion.fail = {}
        self.reconnect()
        self.assertFalse(db.notion_saves_stopped(UID))
        self.assertFalse(self.redis.exists(f"notion_crm_skipped:{UID}"))
        self.deliver("after")
        self.assertEqual(len(self.notion.pages), 2)

    def test_redis_only_reconnect_resets_the_stop_in_the_write_transaction(self):
        self.lose_database("abcde")
        self.notion.fail = {}
        with mock.patch.object(self.redis, "delete", side_effect=db.redis.exceptions.ConnectionError()):
            self.reconnect()
        self.assertFalse(db.notion_saves_stopped(UID))
        self.deliver("after")
        self.assertEqual(len(self.notion.pages), 1)

    def test_skips_do_not_extend_a_stop(self):
        self.lose_database("abcde")
        self.redis.expire(f"notion_crm_refused:{UID}", 60)
        self.notion.fail = {}
        self.deliver("skipped")
        self.assertEqual(self.notion.pages, [])
        self.assertLessEqual(self.redis.ttl(f"notion_crm_refused:{UID}"), 60)
        self.redis.delete(f"notion_crm_refused:{UID}")  # its time is over
        self.deliver("after")
        self.assertEqual(len(self.notion.pages), 1)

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
