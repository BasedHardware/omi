import asyncio
"""Hermetic regression tests for issue #13911.

Drives the real chat-tool handlers in main.py and the real GitHubClient in
github_client.py against mocked module boundaries:

- Optional tool params arrive as JSON null or loosely typed values;
  `coerce_issue_number`/`coerce_limit` must normalize them (or return clean
  validation errors) instead of crashing on int()/min().
- `list_issues`/`get_issue` must return explicit error structures for
  non-200 responses instead of silently returning empty results, and must
  page past pull requests so they cannot starve the requested limit.

Plain python3 + stdlib: all third-party imports are stubbed in sys.modules
while the plugin modules are loaded from disk, same pattern as
test_github_client.py.
"""
import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN_DIR = Path(__file__).resolve().parent

# The settings routes now require a signed session; unit tests are not the place
# to exercise that guard (test_github_settings_auth.py does). A fixed test secret
# lets the success paths mint one.
os.environ.setdefault("GITHUB_SETTINGS_SECRET", "test-settings-secret")


# ---- Third-party stubs -------------------------------------------------

_requests = types.ModuleType("requests")
_requests.get = _requests.post = None

_dotenv = types.ModuleType("dotenv")
_dotenv.load_dotenv = lambda *args, **kwargs: None


class _HTTPException(Exception):
    def __init__(self, status_code=None, detail=None, **kwargs):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class _Request:
    def __init__(self, payload=None):
        self._payload = payload or {}
        self.cookies = {}

    async def json(self):
        return self._payload


def _settings_request(uid="u1", payload=None):
    request = _Request(payload)
    request.cookies = {main.COOKIE_NAME: main.session_value(uid)}
    return request


def _Query(default=None, **kwargs):
    return default


class _FastAPI:
    """Minimal FastAPI stand-in: route decorators record handlers."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.routes = {}

    def _register(self, method, path):
        def decorator(fn):
            self.routes[(method, path)] = fn
            return fn

        return decorator

    def get(self, path, **kwargs):
        return self._register("GET", path)

    def post(self, path, **kwargs):
        return self._register("POST", path)


_fastapi = types.ModuleType("fastapi")
_fastapi.FastAPI = _FastAPI
_fastapi.Request = _Request
_fastapi.HTTPException = _HTTPException
_fastapi.Query = _Query

_responses = types.ModuleType("fastapi.responses")


class _StubResponse:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.status_code = kwargs.get("status_code", 200)
        self.content = kwargs.get("content", args[0] if args else "")
        self.body = self.content.encode("utf-8") if isinstance(self.content, str) else self.content

    def set_cookie(self, *args, **kwargs):
        self.cookie = kwargs


_responses.HTMLResponse = _StubResponse
_responses.RedirectResponse = _StubResponse
_responses.JSONResponse = _StubResponse
_fastapi.responses = _responses


class _BaseModel:
    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


_pydantic = types.ModuleType("pydantic")
_pydantic.BaseModel = _BaseModel

# simple_storage is stubbed so the suite never touches on-disk state
# (its real module reads users_data.json at import).
_simple_storage = types.ModuleType("simple_storage")


class _SimpleUserStorage:
    @staticmethod
    def get_user(uid):
        return None

    @staticmethod
    def is_authenticated(uid):
        return False

    @staticmethod
    def has_selected_repo(uid):
        return False

    @staticmethod
    def save_user(**kwargs):
        return True

    @staticmethod
    def update_repo_selection(uid, selected_repo):
        return False

    @staticmethod
    def save_agent_provider(uid, provider):
        return False

    @staticmethod
    def get_agent_provider(uid):
        return None

    @staticmethod
    def save_agent_api_key(uid, provider, api_key):
        return False

    @staticmethod
    def get_agent_api_key(uid, provider):
        return None

    @staticmethod
    def delete_agent_api_key(uid, provider):
        return False


_simple_storage.SimpleUserStorage = _SimpleUserStorage

# issue_detector is stubbed so no OpenAI client is constructed.
_issue_detector = types.ModuleType("issue_detector")


async def _ai_select_labels(*args, **kwargs):
    return []


_issue_detector.ai_select_labels = _ai_select_labels

# Account binding is exercised against real signed grants and state cookies in
# plugins/test_omi_plugin_auth.py; here the stub names the account each check yields.
_plugin_auth = types.ModuleType("omi_plugin_auth")
_plugin_auth.page_account = lambda request, uid, omi_token=None: uid
_plugin_auth.require_status = lambda request, uid: uid
_plugin_auth.finish_oauth = lambda request, state: None
_plugin_auth.session_uid = lambda request: None
_plugin_auth.start_oauth = lambda response, uid, state=None: state
_plugin_auth.start_session = lambda response, uid: response
_plugin_auth.clear_oauth = lambda response: response
_plugin_auth.signin_required_page = lambda app_name: _StubResponse(content="signin", status_code=401)

STUBS = {
    "requests": _requests,
    "dotenv": _dotenv,
    "fastapi": _fastapi,
    "fastapi.responses": _responses,
    "pydantic": _pydantic,
    "simple_storage": _simple_storage,
    "issue_detector": _issue_detector,
    "omi_plugin_auth": _plugin_auth,
}


def _load(name):
    spec = importlib.util.spec_from_file_location(name, PLUGIN_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Load the real plugin modules in dependency order inside the stubbed
# environment, then expose them under their importable names for main.py.
with patch.dict(sys.modules, STUBS):
    models = _load("models")
    github_client = _load("github_client")
    agent_providers = _load("agent_providers")
    github_tools_auth = _load("github_tools_auth")
    _real = {
        "models": models,
        "github_client": github_client,
        "agent_providers": agent_providers,
        "github_tools_auth": github_tools_auth,
    }
    with patch.dict(sys.modules, _real):
        main = _load("main")


# ---- Fakes and helpers --------------------------------------------------


class FakeResponse:
    def __init__(self, payload, status_code=200, links=None, text=""):
        self._payload = payload
        self.status_code = status_code
        self.links = links or {}
        self.text = text

    def json(self):
        return self._payload


USER = {"access_token": "tok", "selected_repo": "owner/repo"}


def call_tool(path, payload):
    handler = main.app.routes[("POST", path)]
    return asyncio.run(handler(_Request(payload)))


def issue_payload(number, pull_request=False):
    issue = {
        "number": number,
        "title": f"Issue {number}",
        "state": "open",
        "body": "body",
        "labels": [],
        "html_url": f"https://github.com/owner/repo/issues/{number}",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
        "user": {"login": "octocat"},
        "assignees": [],
        "comments": 0,
    }
    if pull_request:
        issue["pull_request"] = {"url": "..."}
    return issue


def authed(user=None):
    return patch.object(main.SimpleUserStorage, "get_user", return_value=user or USER)


# ---- Coercion helpers ----------------------------------------------------


class CoerceIssueNumberTests(unittest.TestCase):
    def test_accepts_clean_and_formatted_values(self):
        for raw in (42, "42", "#42", " 42 ", "  #42  ", 42.0):
            number, error = main.coerce_issue_number(raw)
            self.assertIsNone(error, raw)
            self.assertEqual(number, 42, raw)

    def test_missing_reports_required(self):
        number, error = main.coerce_issue_number(None)
        self.assertIsNone(number)
        self.assertIn("required", error)

    def test_rejects_non_numeric_and_non_positive(self):
        for raw in ("abc", "#abc", "", "#", "4.5", 4.5, 0, -3, True, [], {}):
            number, error = main.coerce_issue_number(raw)
            self.assertIsNone(number, raw)
            self.assertIsNotNone(error, raw)


class CoerceLimitTests(unittest.TestCase):
    def test_none_falls_back_to_default(self):
        limit, error = main.coerce_limit(None)
        self.assertIsNone(error)
        self.assertEqual(limit, 10)

    def test_coerces_strings_floats_and_clamps(self):
        self.assertEqual(main.coerce_limit(5), (5, None))
        self.assertEqual(main.coerce_limit("25"), (25, None))
        self.assertEqual(main.coerce_limit(7.0), (7, None))
        self.assertEqual(main.coerce_limit(500), (50, None))

    def test_rejects_invalid(self):
        for raw in ("abc", "4.5", 4.5, 0, -10, True, [], {}):
            limit, error = main.coerce_limit(raw)
            self.assertIsNone(limit, raw)
            self.assertIsNotNone(error, raw)


# ---- tool_get_issue ------------------------------------------------------


class GetIssueToolTests(unittest.TestCase):
    def test_hash_prefixed_issue_number_is_coerced(self):
        with authed(), patch.object(
            github_client.requests, "get", return_value=FakeResponse(issue_payload(42))
        ) as get:
            resp = call_tool("/tools/get_issue", {"uid": "u1", "issue_number": "#42"})

        self.assertIsNone(resp.error)
        self.assertIn("#42", resp.result)
        self.assertTrue(get.call_args.args[0].endswith("/repos/owner/repo/issues/42"))

    def test_non_numeric_issue_number_returns_validation_error(self):
        with authed(), patch.object(github_client.requests, "get") as get:
            resp = call_tool("/tools/get_issue", {"uid": "u1", "issue_number": "abc"})

        self.assertIsNone(resp.result)
        self.assertIn("Invalid issue number", resp.error)
        get.assert_not_called()

    def test_missing_issue_number_returns_validation_error(self):
        with authed(), patch.object(github_client.requests, "get") as get:
            resp = call_tool("/tools/get_issue", {"uid": "u1"})

        self.assertIn("required", resp.error)
        get.assert_not_called()

    def test_404_reports_not_found(self):
        with authed(), patch.object(
            github_client.requests,
            "get",
            return_value=FakeResponse({"message": "Not Found"}, status_code=404),
        ):
            resp = call_tool("/tools/get_issue", {"uid": "u1", "issue_number": 99})

        self.assertIsNone(resp.result)
        self.assertIn("not found", resp.error.lower())

    def test_api_error_is_propagated_not_reported_as_not_found(self):
        # A 403 rate-limit must surface the GitHub error, not "not found".
        with authed(), patch.object(
            github_client.requests,
            "get",
            return_value=FakeResponse({"message": "API rate limit exceeded"}, status_code=403),
        ):
            resp = call_tool("/tools/get_issue", {"uid": "u1", "issue_number": 99})

        self.assertIsNone(resp.result)
        self.assertIn("403", resp.error)
        self.assertIn("rate limit", resp.error.lower())


# ---- tool_add_comment ----------------------------------------------------


class AddCommentToolTests(unittest.TestCase):
    def test_hash_prefixed_issue_number_is_coerced(self):
        with authed(), patch.object(
            github_client.requests,
            "post",
            return_value=FakeResponse(
                {"id": 1, "html_url": "https://github.com/owner/repo/issues/7#issuecomment-1"},
                status_code=201,
            ),
        ) as post:
            resp = call_tool(
                "/tools/add_comment",
                {"uid": "u1", "issue_number": "#7", "body": "hello"},
            )

        self.assertIsNone(resp.error)
        self.assertIn("#7", resp.result)
        self.assertTrue(post.call_args.args[0].endswith("/repos/owner/repo/issues/7/comments"))

    def test_non_numeric_issue_number_returns_validation_error(self):
        with authed(), patch.object(github_client.requests, "post") as post:
            resp = call_tool(
                "/tools/add_comment",
                {"uid": "u1", "issue_number": "seven", "body": "hello"},
            )

        self.assertIsNone(resp.result)
        self.assertIn("Invalid issue number", resp.error)
        post.assert_not_called()

    def test_api_error_is_propagated(self):
        with authed(), patch.object(
            github_client.requests,
            "post",
            return_value=FakeResponse({"message": "Resource not accessible"}, status_code=403),
        ):
            resp = call_tool(
                "/tools/add_comment",
                {"uid": "u1", "issue_number": 7, "body": "hello"},
            )

        self.assertIsNone(resp.result)
        self.assertIn("Resource not accessible", resp.error)


# ---- tool_list_issues ----------------------------------------------------


class ListIssuesToolTests(unittest.TestCase):
    def test_api_error_is_not_reported_as_empty(self):
        # Regression: a 401 must not surface as "No open issues found".
        with authed(), patch.object(
            github_client.requests,
            "get",
            return_value=FakeResponse({"message": "Bad credentials"}, status_code=401),
        ):
            resp = call_tool("/tools/list_issues", {"uid": "u1"})

        self.assertIsNone(resp.result)
        self.assertIn("401", resp.error)
        self.assertIn("Bad credentials", resp.error)

    def test_pull_requests_cannot_starve_the_limit(self):
        # Page 1 is all pull requests; page 2 holds real issues.
        with authed(), patch.object(
            github_client.requests,
            "get",
            side_effect=[
                FakeResponse(
                    [issue_payload(1, pull_request=True), issue_payload(2, pull_request=True)],
                    links={"next": {"url": "page-2"}},
                ),
                FakeResponse([issue_payload(3), issue_payload(4)]),
            ],
        ) as get:
            resp = call_tool("/tools/list_issues", {"uid": "u1", "limit": 2})

        self.assertIsNone(resp.error)
        self.assertIn("#3", resp.result)
        self.assertIn("#4", resp.result)
        self.assertNotIn("#1", resp.result)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[1].kwargs["params"]["page"], 2)

    def test_string_limit_is_coerced(self):
        with authed(), patch.object(
            github_client.requests, "get", return_value=FakeResponse([issue_payload(1)])
        ):
            resp = call_tool("/tools/list_issues", {"uid": "u1", "limit": "1"})

        self.assertIsNone(resp.error)
        self.assertIn("#1", resp.result)

    def test_null_limit_uses_default(self):
        with authed(), patch.object(
            github_client.requests, "get", return_value=FakeResponse([issue_payload(1)])
        ):
            resp = call_tool("/tools/list_issues", {"uid": "u1", "limit": None})

        self.assertIsNone(resp.error)
        self.assertIn("#1", resp.result)

    def test_invalid_limit_returns_validation_error(self):
        with authed(), patch.object(github_client.requests, "get") as get:
            resp = call_tool("/tools/list_issues", {"uid": "u1", "limit": "lots"})

        self.assertIsNone(resp.result)
        self.assertIn("Invalid limit", resp.error)
        get.assert_not_called()

    def test_invalid_state_returns_validation_error(self):
        with authed(), patch.object(github_client.requests, "get") as get:
            resp = call_tool("/tools/list_issues", {"uid": "u1", "state": "bogus"})

        self.assertIsNone(resp.result)
        self.assertIn("Invalid state", resp.error)
        get.assert_not_called()

    def test_empty_repo_still_reports_no_issues(self):
        with authed(), patch.object(
            github_client.requests, "get", return_value=FakeResponse([])
        ):
            resp = call_tool("/tools/list_issues", {"uid": "u1"})

        self.assertIsNone(resp.error)
        self.assertIn("No open issues found", resp.result)


# ---- client return shapes ------------------------------------------------


class ClientContractTests(unittest.TestCase):
    def test_list_issues_returns_error_structure_on_failure(self):
        client = github_client.GitHubClient()
        with patch.object(
            github_client.requests,
            "get",
            return_value=FakeResponse({"message": "Not Found"}, status_code=404),
        ):
            result = asyncio.run(client.list_issues("tok", "owner/repo"))

        self.assertEqual(result["status"], 404)
        self.assertIn("Not Found", result["error"])

    def test_get_issue_returns_error_structure_on_failure(self):
        client = github_client.GitHubClient()
        with patch.object(
            github_client.requests,
            "get",
            return_value=FakeResponse({"message": "Bad credentials"}, status_code=401),
        ):
            result = client.get_issue("tok", "owner/repo", 1)

        self.assertEqual(result["status"], 401)
        self.assertIn("Bad credentials", result["error"])

    def test_get_issue_success_wraps_issue(self):
        client = github_client.GitHubClient()
        with patch.object(
            github_client.requests, "get", return_value=FakeResponse(issue_payload(5))
        ):
            result = client.get_issue("tok", "owner/repo", 5)

        self.assertNotIn("error", result)
        self.assertEqual(result["issue"]["number"], 5)



# ---- repository resolution & disambiguation -------------------------------


class RepoResolutionTests(unittest.TestCase):
    def test_default_repo_fallback_when_param_none(self):
        user = {"selected_repo": "owner/default-repo"}
        repo, err = main.get_repo_for_request(user, None)
        self.assertIsNone(err)
        self.assertEqual(repo, "owner/default-repo")

    def test_default_repo_fallback_when_param_empty(self):
        user = {"selected_repo": "owner/default-repo"}
        repo, err = main.get_repo_for_request(user, "   ")
        self.assertIsNone(err)
        self.assertEqual(repo, "owner/default-repo")

    def test_error_when_no_repo_and_no_default(self):
        user = {}
        repo, err = main.get_repo_for_request(user, None)
        self.assertIsNone(repo)
        self.assertIn("No repository specified", err)

    def test_full_repo_name_accepted(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "BasedHardware/omi")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_url_sanitization(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "https://github.com/BasedHardware/omi.git")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_whitespace_and_slashes_trimmed(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "  /BasedHardware/omi/  ")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_invalid_format_multiple_slashes(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "a/b/c")
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

    def test_invalid_format_forbidden_chars(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "owner/repo<test>")
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

    def test_invalid_param_type_rejected(self):
        user = {}
        repo, err = main.get_repo_for_request(user, 12345)
        self.assertIsNone(repo)
        self.assertIn("Invalid repository parameter", err)

    def test_short_name_single_exact_match_resolves(self):
        user = {
            "available_repos": [
                {"full_name": "BasedHardware/omi"},
                {"full_name": "other-org/some-tool"},
            ]
        }
        repo, err = main.get_repo_for_request(user, "omi")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_short_name_multiple_exact_matches_refuses(self):
        user = {
            "available_repos": [
                {"full_name": "BasedHardware/omi"},
                {"full_name": "fork-user/omi"},
            ]
        }
        repo, err = main.get_repo_for_request(user, "omi")
        self.assertIsNone(repo)
        self.assertIn("Multiple repositories match 'omi'", err)
        self.assertIn("BasedHardware/omi", err)
        self.assertIn("fork-user/omi", err)

    def test_short_name_single_partial_match_resolves(self):
        user = {
            "available_repos": [
                {"full_name": "BasedHardware/omi-mobile"},
                {"full_name": "other-org/some-tool"},
            ]
        }
        repo, err = main.get_repo_for_request(user, "mobile")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi-mobile")

    def test_short_name_multiple_partial_matches_refuses(self):
        user = {
            "available_repos": [
                {"full_name": "org/frontend-web"},
                {"full_name": "org/frontend-mobile"},
            ]
        }
        repo, err = main.get_repo_for_request(user, "frontend")
        self.assertIsNone(repo)
        self.assertIn("Multiple repositories match 'frontend'", err)

    def test_short_name_zero_match_refuses(self):
        user = {
            "available_repos": [
                {"full_name": "org/backend"},
            ]
        }
        repo, err = main.get_repo_for_request(user, "nonexistent")
        self.assertIsNone(repo)
        self.assertIn("not found in your accessible GitHub repositories", err)

    def test_newline_injection_rejected(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "owner/repo\ninjected")
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

    def test_fragment_injection_rejected(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "owner/repo#frag")
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

    def test_path_traversal_rejected(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "owner/..")
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

    def test_non_github_url_rejected(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "https://gitlab.com/owner/repo")
        self.assertIsNone(repo)
        self.assertIn("Only GitHub URLs are supported", err)

    def test_github_url_with_subpath_resolves(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "https://github.com/BasedHardware/omi/issues/42")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_available_repos_as_none_handled_gracefully(self):
        user = {"available_repos": None}
        repo, err = main.get_repo_for_request(user, "omi")
        self.assertIsNone(repo)
        self.assertIn("not found in your accessible GitHub repositories", err)

    def test_available_repos_dirty_types_handled_gracefully(self):
        user = {
            "available_repos": [
                {"full_name": 12345},
                None,
                "string_without_slash",
                {"full_name": "BasedHardware/omi"},
            ]
        }
        repo, err = main.get_repo_for_request(user, "omi")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_short_target_under_3_chars_does_not_flood_partial(self):
        user = {
            "available_repos": [
                {"full_name": "org/alpha"},
                {"full_name": "org/beta"},
            ]
        }
        # "a" is length 1, should not trigger partial matching against alpha or beta
        repo, err = main.get_repo_for_request(user, "a")
        self.assertIsNone(repo)
        self.assertIn("not found in your accessible GitHub repositories", err)

    def test_tool_code_feature_resolves_short_name(self):
        user_data = {
            "access_token": "valid_token",
            "available_repos": [{"full_name": "BasedHardware/omi"}],
        }
        # Fake provider key in env
        with authed(user_data), patch.dict(main.os.environ, {"CURSOR_AGENT_API_KEY": "fake_key", "ANTHROPIC_API_KEY": "fake_key"}), patch.object(
            main.github_client, "get_repo_permissions", return_value={"push": False}
        ):
            resp = call_tool("/tools/code_feature", {
                "uid": "u1",
                "repo": "omi",
                "feature": "add dark mode"
            })
        # Should cleanly reach permissions check on resolved BasedHardware/omi without unpack crash
        self.assertIsNotNone(resp.error)
        self.assertIn("write access", resp.error)

    def test_tool_list_issues_resolves_short_name(self):
        user_data = {
            "access_token": "valid_token",
            "available_repos": [{"full_name": "BasedHardware/omi"}],
        }
        with authed(user_data), patch.object(
            github_client.requests, "get", return_value=FakeResponse([])
        ) as mock_get:
            resp = call_tool("/tools/list_issues", {"uid": "u1", "repo": "omi"})

        self.assertIsNone(resp.error)
        self.assertIn("BasedHardware/omi", resp.result)
        called_url = mock_get.call_args[0][0]
        self.assertIn("/repos/BasedHardware/omi/issues", called_url)

    def test_default_repo_invalid_format_refuses(self):
        user = {"selected_repo": "invalid..format//bad"}
        repo, err = main.get_repo_for_request(user, None)
        self.assertIsNone(repo)
        self.assertIn("Configured default repository is invalid", err)

    def test_single_segment_github_url_refuses(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "https://github.com/lonelyrepo")
        self.assertIsNone(repo)
        self.assertIn("Invalid GitHub URL", err)


class OwnerRepoValidationTests(unittest.TestCase):
    def test_valid_owner_repo(self):
        repo, err = main._validate_owner_repo("  BasedHardware/omi  ")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_valid_with_dots_dashes_underscores(self):
        repo, err = main._validate_owner_repo("my-org_01/project.v2_final")
        self.assertIsNone(err)
        self.assertEqual(repo, "my-org_01/project.v2_final")

    def test_non_string_type_refuses(self):
        repo, err = main._validate_owner_repo(None)
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

    def test_missing_slash_refuses(self):
        repo, err = main._validate_owner_repo("noslash")
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

    def test_extra_slashes_refuses(self):
        repo, err = main._validate_owner_repo("a/b/c")
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

    def test_dot_and_dotdot_refuses(self):
        repo, err = main._validate_owner_repo("owner/..")
        self.assertIsNone(repo)
        self.assertIn("Invalid repository format", err)

        repo2, err2 = main._validate_owner_repo("./repo")
        self.assertIsNone(repo2)
        self.assertIn("Invalid repository format", err2)

    def test_illegal_characters_refuses(self):
        for bad in ["owner/repo<script>", "owner/repo\n", "owner/repo#hash", "owner/repo?query"]:
            repo, err = main._validate_owner_repo(bad)
            self.assertIsNone(repo)
            self.assertIn("Invalid repository format", err)


class UpdateRepoEndpointTests(unittest.TestCase):
    def test_update_repo_user_not_found(self):
        with patch.object(main.SimpleUserStorage, "get_user", return_value=None):
            resp = asyncio.run(main.update_repo(_settings_request("nonexistent"), uid="nonexistent", repo="owner/repo"))
            self.assertFalse(resp["success"])
            self.assertEqual(resp["error"], "User not found")

    def test_update_repo_invalid_format(self):
        user = {"uid": "u1", "available_repos": []}
        with patch.object(main.SimpleUserStorage, "get_user", return_value=user):
            resp = asyncio.run(main.update_repo(_settings_request("u1"), uid="u1", repo="invalid..format//bad"))
            self.assertFalse(resp["success"])
            self.assertIn("Invalid repository", resp["error"])

    def test_update_repo_resolves_short_name(self):
        user = {
            "uid": "u1",
            "available_repos": [{"full_name": "BasedHardware/omi"}],
        }
        with patch.object(main.SimpleUserStorage, "get_user", return_value=user), \
             patch.object(main.SimpleUserStorage, "update_repo_selection", return_value=True) as mock_update:
            resp = asyncio.run(main.update_repo(_settings_request("u1"), uid="u1", repo="omi"))
            self.assertTrue(resp["success"])
            self.assertIn("BasedHardware/omi", resp["message"])
            mock_update.assert_called_once_with("u1", "BasedHardware/omi")

    def test_update_repo_valid_full_name(self):
        user = {"uid": "u1", "available_repos": []}
        with patch.object(main.SimpleUserStorage, "get_user", return_value=user), \
             patch.object(main.SimpleUserStorage, "update_repo_selection", return_value=True) as mock_update:
            resp = asyncio.run(main.update_repo(_settings_request("u1"), uid="u1", repo="org/my-project"))
            self.assertTrue(resp["success"])
            mock_update.assert_called_once_with("u1", "org/my-project")


class CreateIssueToolTests(unittest.TestCase):
    def test_missing_uid_fails(self):
        resp = call_tool("/tools/create_issue", {"title": "Test"})
        self.assertEqual(resp.error, "User ID is required")

    def test_missing_title_fails(self):
        resp = call_tool("/tools/create_issue", {"uid": "u1"})
        self.assertEqual(resp.error, "Issue title is required")

    def test_unauthenticated_fails(self):
        with patch.object(main.SimpleUserStorage, "get_user", return_value=None):
            resp = call_tool("/tools/create_issue", {"uid": "u1", "title": "Test"})
            self.assertIn("connect your GitHub account", resp.error)

    def test_successful_creation_with_string_labels(self):
        user = {"access_token": "tok", "selected_repo": "BasedHardware/omi"}
        with authed(user), patch.object(
            main.github_client, "create_issue",
            return_value={"success": True, "issue_number": 99, "issue_url": "https://github.com/BasedHardware/omi/issues/99"}
        ) as mock_create:
            resp = call_tool("/tools/create_issue", {
                "uid": "u1",
                "title": "Fix crash",
                "body": "Crash details",
                "labels": "bug, critical"
            })
            self.assertIsNone(resp.error)
            self.assertIn("**#99** - Fix crash", resp.result)
            mock_create.assert_called_once()
            call_kwargs = mock_create.call_args[1]
            self.assertEqual(call_kwargs["labels"], ["bug", "critical"])

    def test_successful_creation_with_null_labels(self):
        user = {"access_token": "tok", "selected_repo": "BasedHardware/omi"}
        with authed(user), patch.object(
            main.github_client, "create_issue",
            return_value={"success": True, "issue_number": 100, "issue_url": "https://github.com/BasedHardware/omi/issues/100"}
        ) as mock_create, patch.object(
            main.github_client, "get_repo_labels", return_value=[]
        ):
            resp = call_tool("/tools/create_issue", {
                "uid": "u1",
                "title": "Feature request",
                "labels": None
            })
            self.assertIsNone(resp.error)
            self.assertIn("**#100**", resp.result)
            call_kwargs = mock_create.call_args[1]
            self.assertEqual(call_kwargs["labels"], [])


class NullDataResilienceTests(unittest.TestCase):
    def test_get_issue_with_explicit_null_labels_and_assignees(self):
        raw_issue = {
            "number": 42,
            "title": "Null field issue",
            "state": "open",
            "body": None,
            "labels": None,
            "assignees": None,
            "user": None,
            "html_url": "https://github.com/BasedHardware/omi/issues/42",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
            "comments": 0
        }
        with patch.object(github_client.requests, "get", return_value=FakeResponse(raw_issue)):
            res = main.github_client.get_issue("tok", "BasedHardware/omi", 42)
            self.assertNotIn("error", res)
            issue = res["issue"]
            self.assertEqual(issue["labels"], [])
            self.assertEqual(issue["assignees"], [])
            self.assertIsNone(issue["user"])

    def test_list_issues_with_explicit_null_labels_and_user(self):
        raw_issues = [{
            "number": 1,
            "title": "Item",
            "state": "open",
            "body": None,
            "labels": None,
            "user": None,
            "html_url": "https://github.com/BasedHardware/omi/issues/1",
            "created_at": "2026-01-01T00:00:00Z"
        }]
        with patch.object(github_client.requests, "get", return_value=FakeResponse(raw_issues)):
            res = asyncio.run(main.github_client.list_issues("tok", "BasedHardware/omi"))
            self.assertNotIn("error", res)
            self.assertEqual(len(res["issues"]), 1)
            self.assertEqual(res["issues"][0]["labels"], [])
            self.assertIsNone(res["issues"][0]["user"])


class AddIssueCommentAliasTests(unittest.TestCase):
    def test_add_issue_comment_route_alias_works(self):
        with authed(), patch.object(
            github_client.requests, "post", return_value=FakeResponse({"id": 123, "html_url": "http://ok"}, 201)
        ):
            resp = call_tool("/tools/add_issue_comment", {
                "uid": "u1",
                "issue_number": 42,
                "body": "Alias comment"
            })
            self.assertIsNone(resp.error)
            self.assertIn("Comment Added", resp.result)


class UrlAndSshParsingTests(unittest.TestCase):
    def test_ssh_url_format_resolves(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "git@github.com:BasedHardware/omi.git")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_url_with_auth_credentials_resolves(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "https://user:secret@github.com/BasedHardware/omi")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_url_with_custom_port_resolves(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "https://github.com:443/BasedHardware/omi")
        self.assertIsNone(err)
        self.assertEqual(repo, "BasedHardware/omi")

    def test_spoofed_host_in_userinfo_rejected(self):
        user = {}
        repo, err = main.get_repo_for_request(user, "https://github.com:bypass@evil.com/BasedHardware/omi")
        self.assertIsNone(repo)
        self.assertIn("Only GitHub URLs are supported", err)



class ChatToolExceptionHandlingTests(unittest.TestCase):
    def test_tool_create_issue_exception_returns_stable_error(self):
        with authed(), patch.object(
            main.github_client, "create_issue", side_effect=RuntimeError("internal DB failure: /etc/secrets")
        ):
            resp = call_tool("/tools/create_issue", {"uid": "u1", "title": "Test Bug"})
            self.assertEqual(resp.error, "Failed to create issue due to an internal error.")
            self.assertNotIn("/etc/secrets", resp.error)

    def test_tool_list_repos_exception_returns_stable_error(self):
        with authed(), patch.object(
            main.github_client, "list_user_repos", side_effect=RuntimeError("socket error: leaked-host")
        ):
            resp = call_tool("/tools/list_repos", {"uid": "u1"})
            self.assertEqual(resp.error, "Failed to list repositories due to an internal error.")
            self.assertNotIn("leaked-host", resp.error)

    def test_github_failure_is_not_reported_as_an_empty_account(self):
        refused = types.SimpleNamespace(status_code=502, links={}, json=lambda: {})
        user = {"access_token": "tok", "available_repos": [], "selected_repo": "acme/one"}
        with patch.object(main.SimpleUserStorage, "get_user", return_value=user), patch.object(
            _requests, "get", return_value=refused
        ), patch.object(main.SimpleUserStorage, "save_user") as save_user:
            repos = call_tool("/tools/list_repos", {"uid": "u1"})
            self.assertEqual(repos.error, "Failed to list repositories due to an internal error.")
            labels = call_tool("/tools/list_labels", {"uid": "u1", "repo": "acme/one"})
            self.assertEqual(labels.error, "Failed to list labels due to an internal error.")
            refreshed = asyncio.run(main.refresh_repos(_settings_request(), uid="u1"))
        self.assertEqual(refreshed, {"success": False, "error": "Failed to refresh repositories"})
        save_user.assert_not_called()

    def test_tool_list_issues_exception_returns_stable_error(self):
        with authed(), patch.object(
            main.github_client, "list_issues", side_effect=RuntimeError("query error: leaked-query")
        ):
            resp = call_tool("/tools/list_issues", {"uid": "u1"})
            self.assertEqual(resp.error, "Failed to list issues due to an internal error.")
            self.assertNotIn("leaked-query", resp.error)

    def test_tool_get_issue_exception_returns_stable_error(self):
        with authed(), patch.object(
            main.github_client, "get_issue", side_effect=RuntimeError("timeout error: leaked-timeout")
        ):
            resp = call_tool("/tools/get_issue", {"uid": "u1", "issue_number": 42})
            self.assertEqual(resp.error, "Failed to get issue due to an internal error.")
            self.assertNotIn("leaked-timeout", resp.error)

    def test_tool_list_labels_exception_returns_stable_error(self):
        with authed(), patch.object(
            main.github_client, "get_repo_labels_with_details", side_effect=RuntimeError("label error: leaked-label")
        ):
            resp = call_tool("/tools/list_labels", {"uid": "u1"})
            self.assertEqual(resp.error, "Failed to list labels due to an internal error.")
            self.assertNotIn("leaked-label", resp.error)

    def test_tool_add_comment_exception_returns_stable_error(self):
        with authed(), patch.object(
            main.github_client, "add_issue_comment", side_effect=RuntimeError("comment error: leaked-comment")
        ):
            resp = call_tool("/tools/add_comment", {"uid": "u1", "issue_number": 42, "body": "test comment"})
            self.assertEqual(resp.error, "Failed to add comment due to an internal error.")
            self.assertNotIn("leaked-comment", resp.error)

    def test_a_slow_agent_does_not_block_other_users(self):
        """The provider call can take minutes, so it must leave the event loop free."""
        other_user_served = threading.Event()

        def slow_agent(**kwargs):
            return {"success": False, "message": "free" if other_user_served.wait(5) else "blocked"}

        async def run(handler, payload):
            async def other_user():
                other_user_served.set()

            other_user_served.clear()
            result, _ = await asyncio.gather(handler(_settings_request(payload=payload)), other_user())
            return result

        with authed(), patch.object(main, "run_agent_provider", slow_agent), patch.object(
            main.SimpleUserStorage, "get_agent_api_key", return_value="key"
        ), patch.object(main.github_client, "get_repo_permissions", return_value={"push": True}):
            coded = asyncio.run(run(main.tool_code_feature, {"uid": "u1", "feature": "x", "repo": "acme/one"}))
            tested = asyncio.run(run(main.test_agent, {"uid": "u1", "prompt": "x", "repo": "acme/one"}))
        self.assertEqual(coded.error, "Failed to implement feature: free")
        self.assertEqual(tested["error"], "free")

    def test_tool_code_feature_exception_returns_stable_error(self):
        with authed(), patch.object(
            main.SimpleUserStorage, "get_agent_provider", side_effect=RuntimeError("agent execution crash: leaked-secret")
        ):
            resp = call_tool("/tools/code_feature", {"uid": "u1", "feature": "build feature"})
            self.assertEqual(resp.error, "Failed to implement feature due to an internal error.")
            self.assertNotIn("leaked-secret", resp.error)


class OAuthAndHtmlSinkSanitizationTests(unittest.TestCase):
    def test_auth_start_exception_raises_stable_http_exception(self):
        with patch.object(
            main.github_client, "get_authorization_url", side_effect=RuntimeError("secret connection string: postgres://...")
        ):
            with self.assertRaises(main.HTTPException) as ctx:
                asyncio.run(main.auth_start(_Request(), uid="u1"))
            self.assertEqual(ctx.exception.status_code, 500)
            self.assertEqual(ctx.exception.detail, "OAuth initialization failed")
            self.assertNotIn("secret connection string", ctx.exception.detail)

    def test_auth_callback_error_page_never_reflects_exception_string(self):
        with patch.object(main, "finish_oauth", return_value="user_123"), patch.object(
            main.github_client, "exchange_code_for_token", side_effect=RuntimeError("<script>alert(1)</script> token service down")
        ):
            resp = asyncio.run(main.auth_callback(_Request(), code="auth_code", state="valid_state"))
            self.assertEqual(resp.status_code, 500)
            self.assertIn("Failed to complete authentication. Please try again.", resp.content)
            self.assertNotIn("<script>alert(1)</script>", resp.content)
            self.assertNotIn("token service down", resp.content)

    def test_auth_callback_error_page_escapes_uid_in_retry_link(self):
        with patch.object(
            main, "finish_oauth", return_value='test"><script>alert("uid")</script>'
        ), patch.object(
            main.github_client, "exchange_code_for_token", side_effect=RuntimeError("boom")
        ):
            resp = asyncio.run(main.auth_callback(_Request(), code="auth_code", state="xss_state"))
            self.assertEqual(resp.status_code, 500)
            self.assertNotIn('"><script>alert("uid")</script>', resp.content)

    def test_auth_callback_success_page_escapes_username_and_uid(self):
        with patch.object(main, "finish_oauth", return_value='test"uid'), patch.object(
            main.github_client, "exchange_code_for_token", return_value={"access_token": "tok"}
        ), patch.object(
            main.github_client, "get_user_info", return_value={"login": '<b onmouseover="alert(1)">user</b>'}
        ), patch.object(
            main.github_client, "list_user_repos", return_value=[]
        ), patch.object(
            main.SimpleUserStorage, "save_user"
        ):
            resp = asyncio.run(main.auth_callback(_Request(), code="auth_code", state="ok_state"))
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn('<b onmouseover="alert(1)">', resp.content)
            self.assertIn('&lt;b onmouseover=&quot;alert(1)&quot;&gt;user&lt;/b&gt;', resp.content)
            self.assertNotIn('?uid=test"uid', resp.content)

    AGENT_USER = {
        "access_token": "tok",
        "github_username": "octocat",
        "agent_provider": "cursor",
        "agent_api_keys": {"cursor": "key_0123456789abcdef", "devin": "apk_0123456789abcdef"},
    }

    def _run_page_script(self, script, reply=None):
        """Run the rendered settings script in Node with a minimal DOM; returns what it alerted and fetched."""
        with patch.object(main.SimpleUserStorage, "get_user", return_value=self.AGENT_USER):
            page = asyncio.run(main.root(_Request(), uid="u1")).content
        page_script = page.split("<script>")[1].split("</script>")[0]
        key_box = page.split('id="agentKey"')[1].split(">")[0]
        self.assertNotIn("value=", key_box)
        harness = """
            const elements = {agentProviderSelect: {value: 'cursor'}, agentKey: {value: '', placeholder: ''}};
            const document = {getElementById: id => elements[id] || (elements[id] = {}), addEventListener() {}};
            const window = {location: {}, addEventListener() {}};
            const alerts = [], fetched = [];
            const alert = text => alerts.push(text), confirm = () => true;
            const fetch = async url => { fetched.push(url); return {ok: REPLY.ok, json: async () => REPLY.body}; };
        """
        source = "const REPLY = " + json.dumps(reply) + ";" + harness + page_script + "(async () => {" + script
        source += "console.log(JSON.stringify({alerts, fetched, box: elements.agentKey}));})();"
        done = subprocess.run(["node", "-e", source], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_saving_without_typing_a_key_does_not_overwrite_the_stored_one(self):
        for provider, hint in (("cursor", "key_012345..."), ("devin", "apk_012345...")):
            result = self._run_page_script(
                f"elements.agentProviderSelect.value = '{provider}'; updateAgentPlaceholder(); await saveAgentKey();"
            )
            self.assertEqual(result["box"], {"value": "", "placeholder": hint})
            self.assertEqual(result["fetched"], [])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_agent_key_buttons_report_what_the_server_answered(self):
        save = "elements.agentKey.value = 'key_new'; await saveAgentKey();"
        for script, reply, alert in (
            (save, {"ok": True, "body": {"success": True}}, "API key saved successfully!"),
            (save, {"ok": False, "body": {"detail": "unauthorized"}}, "Failed to save: unauthorized"),
            (save, {"ok": True, "body": {"success": False, "error": "disk"}}, "Failed to save: disk"),
            ("await deleteAgentKey();", {"ok": True, "body": {"success": True}}, "API key removed successfully!"),
            ("await deleteAgentKey();", {"ok": False, "body": {"detail": "unauthorized"}}, "Failed to remove: unauthorized"),
        ):
            with self.subTest(script=script, reply=reply):
                self.assertEqual(self._run_page_script(script, reply)["alerts"], [alert])

    def test_root_page_escapes_unauthenticated_uid(self):
        with patch.object(main.SimpleUserStorage, "get_user", return_value=None):
            resp = asyncio.run(main.root(_Request(), uid='"><script>alert("xss")</script>'))
            self.assertNotIn('"><script>alert("xss")</script>', resp.content)

    def test_root_page_escapes_authenticated_uid_and_username(self):
        malicious_user = {
            "access_token": "tok",
            "github_username": '<script>alert("user")</script>',
            "available_repos": [],
            "selected_repo": "",
        }
        with patch.object(main.SimpleUserStorage, "get_user", return_value=malicious_user):
            resp = asyncio.run(main.root(_Request(), uid='"><script>alert("auth_uid")</script>'))
            self.assertNotIn('<script>alert("user")</script>', resp.content)
            self.assertNotIn('"><script>alert("auth_uid")</script>', resp.content)


class OAuthCallbackRebindTests(unittest.TestCase):
    """Already-linked users must recover, while other identities stay blocked."""

    EXISTING = {
        "uid": "u1",
        "access_token": "old-token",
        "github_username": "Octocat",
        "available_repos": [],
        "selected_repo": "",
    }

    def _run_callback(self, login, user=None, request=None, state="rebind_state", state_uid="u1", plugin_session=None, repos=()):
        with patch.object(main, "finish_oauth", return_value=state_uid), patch.object(
            main, "session_uid", return_value=plugin_session
        ), patch.object(main.SimpleUserStorage, "get_user", return_value=user), patch.object(
            main.github_client, "exchange_code_for_token", return_value={"access_token": "new-token"}
        ), patch.object(
            main.github_client, "get_user_info", return_value={"login": login}
        ), patch.object(
            main.github_client, "list_user_repos", return_value=list(repos)
        ), patch.object(
            main.SimpleUserStorage, "save_user"
        ) as save_user:
            resp = asyncio.run(main.auth_callback(request or _Request(), code="c", state=state))
        return resp, save_user

    def test_same_identity_reauth_recovers_a_linked_user_without_a_session(self):
        resp, save_user = self._run_callback("octocat", user=self.EXISTING)
        self.assertEqual(resp.status_code, 200)
        save_user.assert_called_once()
        self.assertEqual(resp.cookie["key"], main.COOKIE_NAME)

    def test_signing_in_again_keeps_the_chosen_repository(self):
        user = {**self.EXISTING, "selected_repo": "acme/two"}
        repos = [{"full_name": "acme/one"}, {"full_name": "acme/two"}]
        _, save_user = self._run_callback("octocat", user=user, repos=repos)
        self.assertEqual(save_user.call_args.kwargs["selected_repo"], "acme/two")
        _, save_user = self._run_callback("octocat", user=user, repos=repos[:1])
        self.assertEqual(save_user.call_args.kwargs["selected_repo"], "acme/one")

    def test_different_identity_cannot_rebind_without_a_session(self):
        resp, save_user = self._run_callback("attacker", user=self.EXISTING)
        self.assertEqual(resp.status_code, 403)
        self.assertIn("Already Connected", resp.content)
        save_user.assert_not_called()
        self.assertFalse(hasattr(resp, "cookie"))

    def test_valid_session_can_rebind_a_different_identity(self):
        request = _Request()
        request.cookies = {main.COOKIE_NAME: main.session_value("u1")}
        resp, save_user = self._run_callback("attacker", user=self.EXISTING, request=request)
        self.assertEqual(resp.status_code, 200)
        save_user.assert_called_once()

    def test_first_link_for_an_unlinked_uid_is_still_allowed(self):
        resp, save_user = self._run_callback("octocat", user=None)
        self.assertEqual(resp.status_code, 200)
        save_user.assert_called_once()

    def test_state_not_started_in_this_browser_is_rejected(self):
        resp, save_user = self._run_callback("octocat", user=None, state_uid=None)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Invalid State", resp.content)
        save_user.assert_not_called()

    def test_plugin_session_can_rebind_a_different_identity(self):
        resp, save_user = self._run_callback("other", user=self.EXISTING, plugin_session="u1")
        self.assertEqual(resp.status_code, 200)
        save_user.assert_called_once()

    def test_plugin_session_for_another_account_cannot_rebind(self):
        resp, save_user = self._run_callback("attacker", user=self.EXISTING, plugin_session="u2")
        self.assertEqual(resp.status_code, 403)
        save_user.assert_not_called()


class SettingsPageAccountBindingTests(unittest.TestCase):
    """Pages that show or start a GitHub binding need the account's Omi grant or session."""

    LINKED = {
        "access_token": "victim-token",
        "github_username": "victim-login",
        "available_repos": [{"full_name": "victim/private-repo", "private": True}],
        "selected_repo": "victim/private-repo",
        "agent_api_keys": {"cursor": "sk-victim-agent-key-123"},
    }

    def test_settings_page_without_grant_discloses_nothing(self):
        with patch.object(main, "page_account", return_value=None), patch.object(
            main.SimpleUserStorage, "get_user", return_value=self.LINKED
        ) as get_user:
            resp = asyncio.run(main.root(_Request(), uid="victim", omi_token=None))
        self.assertEqual(resp.status_code, 401)
        get_user.assert_not_called()
        for secret in ("victim-login", "victim/private-repo", "sk-victim-"):
            self.assertNotIn(secret, resp.content)

    def test_landing_without_uid_stays_public(self):
        with patch.object(main, "page_account") as page_account:
            resp = asyncio.run(main.root(_Request(), uid=None))
        self.assertEqual(resp["status"], "active")
        page_account.assert_not_called()

    def test_auth_start_without_grant_does_not_start_oauth(self):
        with patch.object(main, "page_account", return_value=None), patch.object(
            main.github_client, "get_authorization_url"
        ) as authorize, patch.object(main, "start_oauth") as start_oauth:
            resp = asyncio.run(main.auth_start(_Request(), uid="victim", omi_token=None))
        self.assertEqual(resp.status_code, 401)
        authorize.assert_not_called()
        start_oauth.assert_not_called()

    def test_auth_start_binds_the_state_to_this_browser(self):
        with patch.object(main.github_client, "get_authorization_url", return_value="https://github.invalid/authorize"), \
                patch.object(main, "start_oauth") as start_oauth:
            asyncio.run(main.auth_start(_Request(), uid="u1", omi_token="grant"))
        start_oauth.assert_called_once()
        self.assertEqual(start_oauth.call_args.args[1], "u1")
        state = start_oauth.call_args.args[2]
        self.assertGreaterEqual(len(state), 32)
        self.assertNotIn("u1", state)

    def test_setup_status_requires_a_status_grant(self):
        def deny(request, uid):
            raise main.HTTPException(status_code=401, detail="unauthorized")

        with patch.object(main, "require_status", side_effect=deny), patch.object(
            main.SimpleUserStorage, "is_authenticated"
        ) as is_authenticated:
            with self.assertRaises(main.HTTPException) as ctx:
                asyncio.run(main.check_setup(_Request(), uid="victim"))
        self.assertEqual(ctx.exception.status_code, 401)
        is_authenticated.assert_not_called()


class JsonEndpointErrorHandlingTests(unittest.TestCase):
    def test_update_repo_exception_returns_stable_error(self):
        with patch.object(main.SimpleUserStorage, "get_user", side_effect=RuntimeError("db crash: /secret/path")):
            resp = asyncio.run(main.update_repo(_settings_request("u1"), uid="u1", repo="owner/repo"))
            self.assertEqual(resp, {"success": False, "error": "Failed to update repository"})

    def test_refresh_repos_exception_returns_stable_error(self):
        with patch.object(main.SimpleUserStorage, "get_user", side_effect=RuntimeError("db crash: /secret/path")):
            resp = asyncio.run(main.refresh_repos(_settings_request("u1"), uid="u1"))
            self.assertEqual(resp, {"success": False, "error": "Failed to refresh repositories"})

    def test_check_repo_access_exception_returns_stable_error(self):
        with patch.object(main.SimpleUserStorage, "get_user", side_effect=RuntimeError("db crash: /secret/path")):
            resp = asyncio.run(main.check_repo_access(_settings_request("u1"), uid="u1", repo="owner/repo"))
            self.assertEqual(resp, {"success": False, "error": "Failed to check repository access"})

    def test_save_agent_provider_exception_returns_stable_error(self):
        with patch.object(main.SimpleUserStorage, "get_user", side_effect=RuntimeError("db crash: /secret/path")):
            resp = asyncio.run(main.save_agent_provider(_settings_request("u1"), uid="u1", provider="cursor"))
            self.assertEqual(resp, {"success": False, "error": "Failed to save agent provider"})

    def test_save_agent_key_exception_returns_stable_error(self):
        with patch.object(main.SimpleUserStorage, "get_user", side_effect=RuntimeError("db crash: /secret/path")):
            resp = asyncio.run(main.save_agent_key(_settings_request("u1"), uid="u1", provider="cursor", key="secret-key"))
            self.assertEqual(resp, {"success": False, "error": "Failed to save agent key"})

    def test_delete_agent_key_exception_returns_stable_error(self):
        with patch.object(main.SimpleUserStorage, "delete_agent_api_key", side_effect=RuntimeError("db crash: /secret/path")):
            resp = asyncio.run(main.delete_agent_key(_settings_request("u1"), uid="u1", provider="cursor"))
            self.assertEqual(resp, {"success": False, "error": "Failed to delete agent key"})

    def test_test_agent_exception_returns_stable_error(self):
        with patch.object(main.SimpleUserStorage, "get_user", side_effect=RuntimeError("db crash: /secret/path")):
            resp = asyncio.run(main.test_agent(_settings_request("u1", {"uid": "u1", "prompt": "hello"})))
            self.assertEqual(resp, {"success": False, "error": "Failed to execute agent test"})

    def test_test_agent_missing_session_surfaces_401(self):
        with self.assertRaises(main.HTTPException) as ctx:
            asyncio.run(main.test_agent(_Request({"uid": "u1", "prompt": "hello"})))
        self.assertEqual(ctx.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
