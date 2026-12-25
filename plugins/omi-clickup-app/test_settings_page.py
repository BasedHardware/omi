"""Hermetic production-handler tests for the settings page; framework, storage and ClickUp are doubles."""
import asyncio
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


class Framework:
    def __init__(self, *args, **kwargs):
        pass

    def get(self, *args, **kwargs):
        return lambda function: function

    post = on_event = get


os.environ.setdefault("CLICKUP_SETTINGS_SECRET", "test-clickup-settings-secret")


class Response:
    def __init__(self, content=None, status_code=200, **kwargs):
        self.content = content
        self.status_code = status_code
        self.cookies = {}
        self.headers = {}
        self.__dict__.update(kwargs)

    def set_cookie(self, key, value="", **kwargs):
        self.cookies[key] = {"value": value, **kwargs}
        self.headers["set-cookie"] = f"{key}={value}"


def module(name, **attributes):
    value = types.ModuleType(name)
    value.__dict__.update(attributes)
    return value


stubs = {
    "dotenv": module("dotenv", load_dotenv=lambda: None),
    "fastapi": module("fastapi", FastAPI=Framework, Request=Framework, Query=Framework, Depends=Framework, HTTPException=Exception),
    "fastapi.responses": module("fastapi.responses", HTMLResponse=Response, RedirectResponse=Response, JSONResponse=Response),
    "simple_storage": module("simple_storage", SimpleUserStorage=Mock(), SimpleSessionStorage=Mock()),
    "clickup_client": module("clickup_client", ClickUpClient=Mock),
    "task_detector": module("task_detector", TaskDetector=Mock),
    "omi_notifications": module("omi_notifications", notify_task_created=Mock(), notify_task_failed=Mock()),
}
spec = importlib.util.spec_from_file_location("clickup_main_under_test", Path(__file__).with_name("main.py"))
main = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, stubs):
    spec.loader.exec_module(main)
# Account binding is covered by plugins/test_omi_plugin_auth.py; let the page render here.
main.page_account = lambda request, uid, omi_token=None: uid
main.start_session = lambda response, uid: response
# The real state-cookie round trip runs in plugins/test_omi_plugin_auth.py; here each
# test names the account the browser-bound state resolves to.
main.clear_oauth = lambda response: response
main.session_uid = lambda request: None


def user_with(lists, team_name="Acme", timezone="UTC"):
    return {
        "access_token": "token",
        "team_name": team_name,
        "selected_list": "l1",
        "available_lists": lists,
        "timezone": timezone,
    }


class SettingsPageTests(unittest.TestCase):
    def render(self, lists, uid="u1", team_name="Acme", timezone="UTC"):
        with patch.object(main.SimpleUserStorage, "get_user", return_value=user_with(lists, team_name=team_name, timezone=timezone)):
            return asyncio.run(main.root(None, uid=uid)).content

    def test_folder_lists_are_labelled_by_folder(self):
        page = self.render([
            {"id": "l1", "name": "Inbox", "space_name": "Engineering"},
            {"id": "l2", "name": "Bugs", "space_name": "Engineering", "folder_id": "f1", "folder_name": "Sprint 1"},
        ])

        self.assertIn('<option value="l1" selected>Inbox (Engineering)</option>', page)
        self.assertIn('<option value="l2" >Sprint 1 / Bugs (Engineering)</option>', page)

    def test_list_names_are_escaped_in_the_picker(self):
        # ClickUp names are user-controlled; a list, folder or space named with
        # markup must render as text in the option, not as markup.
        page = self.render([
            {
                "id": "l2",
                "name": "<script>Bugs</script>",
                "space_name": "Eng & Co",
                "folder_id": "f1",
                "folder_name": "<b>Sprint</b>",
            },
        ])

        self.assertIn(
            '<option value="l2" >&lt;b&gt;Sprint&lt;/b&gt; / &lt;script&gt;Bugs&lt;/script&gt; (Eng &amp; Co)</option>',
            page,
        )
        self.assertNotIn("<script>Bugs</script>", page)
        self.assertNotIn("<b>Sprint</b>", page)

    def test_team_name_and_timezone_are_escaped_on_settings_page(self):
        page = self.render(
            lists=[],
            team_name='<script>alert("team")</script>',
            timezone='<b>UTC+1</b>',
        )
        self.assertIn('&lt;script&gt;alert(&quot;team&quot;)&lt;/script&gt;', page)
        self.assertNotIn('<script>alert("team")</script>', page)
        self.assertIn('&lt;b&gt;UTC+1&lt;/b&gt;', page)
        self.assertNotIn('<span><b>UTC+1</b></span>', page)

    def test_uid_serialized_safely_in_script_and_unauthenticated_page(self):
        # Unauthenticated: uid is properly URL-encoded and attribute-escaped in connect link
        with patch.object(main.SimpleUserStorage, "get_user", return_value=None):
            unauth_page = asyncio.run(main.root(None, uid='user"123<script>')).content
            self.assertIn('href="/auth?uid=user%22123%3Cscript%3E"', unauth_page)
            self.assertNotIn('href="/auth?uid=user"123<script>"', unauth_page)

        # Authenticated: uid is safely serialized as JSON and encoded via encodeURIComponent
        auth_page = self.render([], uid='user"123<script>')
        self.assertIn('const CURRENT_UID = "user\\"123<script>";', auth_page)
        self.assertIn('const ENCODED_UID = encodeURIComponent(CURRENT_UID);', auth_page)
        self.assertIn("fetch('/update-list?uid=' + ENCODED_UID", auth_page)
        self.assertIn("fetch('/refresh-lists?uid=' + ENCODED_UID", auth_page)
        self.assertIn("fetch('/update-timezone?uid=' + ENCODED_UID", auth_page)
        self.assertIn("fetch('/logout?uid=' + ENCODED_UID", auth_page)

    def test_authenticated_page_escapes_script_element_terminator_in_uid(self):
        malicious_uid = "user</script><script>alert('xss')</script>"
        auth_page = self.render([], uid=malicious_uid)

        self.assertIn('const CURRENT_UID = "user<\\/script><script>alert(\'xss\')<\\/script>";', auth_page)
        self.assertNotIn('const CURRENT_UID = "user</script>', auth_page)
        self.assertNotIn('</script><script>alert', auth_page)

    def test_dev_interface_uid_escaped(self):
        test_page = asyncio.run(main.test_interface(uid='user" onfocus="alert(1)', dev="true")).content
        self.assertIn('value="user&quot; onfocus=&quot;alert(1)"', test_page)
        self.assertNotIn('value="user" onfocus="alert(1)"', test_page)

    def _req(self, cookies=None, scheme="https"):
        return types.SimpleNamespace(
            cookies=cookies or {},
            url=types.SimpleNamespace(scheme=scheme),
        )

    def _authed_req(self, uid):
        return self._req({main.COOKIE_NAME: main.session_value(uid)})

    def test_mutations_fail_closed_503_when_secret_unset(self):
        with patch.dict(os.environ, {"CLICKUP_SETTINGS_SECRET": ""}):
            for call in (
                lambda: asyncio.run(main.update_list(self._req(), uid="u1", list="L2")),
                lambda: asyncio.run(main.update_timezone(self._req(), uid="u1", timezone="UTC")),
                lambda: asyncio.run(main.refresh_lists(self._req(), uid="u1")),
                lambda: asyncio.run(main.logout(self._req(), uid="u1")),
            ):
                with self.assertRaises(main.HTTPException) as ctx:
                    call()
                self.assertEqual(ctx.exception.status_code, 503)

    def test_mutations_reject_missing_mismatched_and_tampered_cookies(self):
        bad_requests = [
            self._req(),
            self._authed_req("attacker"),
            self._req({main.COOKIE_NAME: "u1.deadbeef"}),
        ]
        for req in bad_requests:
            for call in (
                lambda r=req: asyncio.run(main.update_list(r, uid="u1", list="L2")),
                lambda r=req: asyncio.run(main.update_timezone(r, uid="u1", timezone="UTC")),
                lambda r=req: asyncio.run(main.refresh_lists(r, uid="u1")),
                lambda r=req: asyncio.run(main.logout(r, uid="u1")),
            ):
                with self.assertRaises(main.HTTPException) as ctx:
                    call()
                self.assertEqual(ctx.exception.status_code, 401)

    LINKED = {"access_token": "cu-victim", "team_id": "T-VICTIM", "team_name": "Victim", "clickup_user_id": "1"}

    def _callback(self, team, user_id, *, state_uid="u1", request=None, plugin_session=None, linked=None):
        with patch.object(main, "finish_oauth", return_value=state_uid) as finish_mock, patch.object(
            main, "session_uid", return_value=plugin_session
        ), patch.object(
            main.SimpleUserStorage, "get_user", return_value=self.LINKED if linked is None else linked
        ), patch.object(main.SimpleUserStorage, "save_user") as save_mock, patch.object(
            main.clickup_client, "exchange_code_for_token", return_value={"access_token": "cu-new"}
        ) as exchange_mock, patch.object(
            main.clickup_client, "get_authorized_user", return_value={"id": user_id}
        ), patch.object(
            main.clickup_client, "get_workspaces", return_value=[{"id": team, "name": "Team"}]
        ), patch.object(
            main.clickup_client, "get_all_lists", return_value=[]
        ) as lists_mock, patch.object(
            main.clickup_client, "get_workspace_members", return_value=[]
        ):
            req = request or self._req()
            response = asyncio.run(main.auth_callback(req, code="code", state="st"))
        finish_mock.assert_called_once_with(req, "st")
        return response, save_mock, exchange_mock, lists_mock

    def test_oauth_callback_rejects_a_state_not_started_in_this_browser(self):
        response, save_mock, exchange_mock, _ = self._callback("T-VICTIM", 1, state_uid=None)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Invalid State", response.content)
        exchange_mock.assert_not_called()
        save_mock.assert_not_called()

    def test_oauth_callback_blocks_cross_workspace_rebind_without_session(self):
        response, save_mock, _, lists_mock = self._callback("T-ATTACKER", 9)
        self.assertEqual(response.status_code, 403)
        self.assertIn("Already Connected", response.content)
        self.assertNotIn(main.COOKIE_NAME, response.cookies)
        save_mock.assert_not_called()
        lists_mock.assert_not_called()

    def test_oauth_callback_same_workspace_alone_cannot_rebind(self):
        response, save_mock, _, _ = self._callback("T-VICTIM", 9)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(main.COOKIE_NAME, response.cookies)
        save_mock.assert_not_called()

    def test_oauth_callback_legacy_link_without_stored_user_needs_a_session(self):
        legacy = {"access_token": "cu-victim", "team_id": "T-VICTIM"}
        response, save_mock, _, _ = self._callback("T-VICTIM", 1, linked=legacy)
        self.assertEqual(response.status_code, 403)
        save_mock.assert_not_called()

    def test_oauth_callback_same_clickup_user_reconnects_and_sets_cookie(self):
        response, save_mock, _, _ = self._callback("T-OTHER", 1)
        self.assertEqual(response.status_code, 200)
        self.assertIn(main.COOKIE_NAME, response.cookies)
        self.assertTrue(response.cookies[main.COOKIE_NAME]["httponly"])
        self.assertEqual(response.cookies[main.COOKIE_NAME]["samesite"], "lax")
        self.assertTrue(response.cookies[main.COOKIE_NAME]["secure"])
        save_mock.assert_called_once()
        self.assertEqual(save_mock.call_args.kwargs["clickup_user_id"], "1")

    def test_oauth_callback_rebinds_with_the_plugin_session(self):
        response, save_mock, _, _ = self._callback("T-ATTACKER", 9, plugin_session="u1")
        self.assertEqual(response.status_code, 200)
        save_mock.assert_called_once()

    def test_oauth_callback_plugin_session_for_another_account_cannot_rebind(self):
        response, save_mock, _, _ = self._callback("T-VICTIM", 9, plugin_session="attacker")
        self.assertEqual(response.status_code, 403)
        save_mock.assert_not_called()


class RealStorageTests(unittest.TestCase):
    """The same routes on the real user storage, so its signature cannot drift from the callers."""

    WORKSPACES = [{"id": "T1", "name": "Acme"}]
    LISTS = [{"id": "l1", "name": "Inbox"}, {"id": "l2", "name": "Bugs"}]
    MEMBERS = [{"id": 7, "username": "ann"}]

    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "clickup_storage_under_test", Path(__file__).with_name("simple_storage.py")
        )
        self.storage = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.storage)
        self.storage.users = {}
        for patcher in (
            patch.object(self.storage, "save_users"),
            patch.object(main, "SimpleUserStorage", self.storage.SimpleUserStorage),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.request = types.SimpleNamespace(
            cookies={main.COOKIE_NAME: main.session_value("u1")}, url=types.SimpleNamespace(scheme="https")
        )

    def clickup(self, **overrides):
        answers = {
            "exchange_code_for_token": Mock(return_value={"access_token": "cu-new"}),
            "get_authorized_user": Mock(return_value={"id": 1}),
            "get_workspaces": Mock(return_value=self.WORKSPACES),
            "get_all_lists": Mock(return_value=self.LISTS),
            "get_workspace_members": Mock(return_value=self.MEMBERS),
        }
        answers.update(overrides)
        return patch.multiple(main.clickup_client, **answers)

    def sign_in(self, **overrides):
        with self.clickup(**overrides), patch.object(main, "finish_oauth", return_value="u1"):
            return asyncio.run(main.auth_callback(self.request, code="code", state="st"))

    def refresh(self, **overrides):
        with self.clickup(**overrides):
            return asyncio.run(main.refresh_lists(self.request, uid="u1"))

    def test_sign_in_then_refresh_store_the_account(self):
        self.assertIn("Successfully Connected", self.sign_in().content)
        user = self.storage.users["u1"]
        self.assertEqual((user["access_token"], user["selected_list"]), ("cu-new", "l1"))
        self.assertEqual(user["timezone"], "America/Los_Angeles")

        self.assertEqual(self.refresh(), {"success": True, "lists_count": 2})
        self.assertEqual(self.storage.users["u1"]["timezone"], "America/Los_Angeles")

    def test_signing_in_again_keeps_the_chosen_list_and_time_zone(self):
        self.sign_in()
        self.storage.users["u1"].update(selected_list="l2", timezone="Europe/Berlin")
        self.sign_in()
        user = self.storage.users["u1"]
        self.assertEqual((user["selected_list"], user["timezone"]), ("l2", "Europe/Berlin"))

        self.sign_in(get_all_lists=Mock(return_value=self.LISTS[:1]))
        self.assertEqual(self.storage.users["u1"]["selected_list"], "l1")

    def test_signing_in_again_keeps_the_members_when_they_cannot_be_read(self):
        self.sign_in()
        failed = Mock(return_value=[])  # what get_workspace_members returns on failure
        self.sign_in(get_workspace_members=failed)
        self.assertEqual(self.storage.users["u1"]["available_members"], self.MEMBERS)

        # The members of another workspace would be wrong people.
        self.sign_in(get_workspace_members=failed, get_workspaces=Mock(return_value=[{"id": "T2", "name": "Other"}]))
        self.assertEqual(self.storage.users["u1"]["available_members"], [])

    def test_failed_refresh_keeps_the_stored_lists(self):
        self.sign_in()
        for method in ("get_workspaces", "get_all_lists"):
            with self.subTest(method=method):
                result = self.refresh(**{method: Mock(side_effect=Exception("500"))})
                self.assertEqual(result, {"success": False, "error": "Failed to refresh lists from ClickUp."})
                self.assertEqual(self.storage.users["u1"]["available_lists"], self.LISTS)

        self.assertTrue(self.refresh(get_workspace_members=Mock(return_value=[]))["success"])
        self.assertEqual(self.storage.users["u1"]["available_members"], self.MEMBERS)


if __name__ == "__main__":
    unittest.main()
