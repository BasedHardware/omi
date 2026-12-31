"""Generate vectors.json and the page constants from the Python sign-in router.

Run from the repository root with the backend virtualenv, no network and no credentials:

    backend/.venv/bin/python -I backend-go/internal/api/authsession/rules/testdata/gen_vectors.py

It never imports backend/routers/auth.py (that would import Firebase and Redis clients).
It parses the file and executes only the pure helpers named in PURE, so every expected
value in vectors.json is produced by the serving Python source, not typed by hand.
All inputs are synthetic.
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[6]
AUTH = ROOT / "backend" / "routers" / "auth.py"
TEMPLATES = ROOT / "backend" / "templates"
HERE = pathlib.Path(__file__).resolve().parent

PURE = {
    "_validate_redirect_uri",
    "_is_valid_scheme",
    "_is_valid_pkce_value",
    "_validate_pkce_challenge",
    "_code_challenge_for_verifier",
    "_verify_pkce_code_verifier",
    "_auth_flow_id_from_state",
    "_build_callback_redirect_url",
    "_bounded_provider_error",
    "_parse_apple_user_name",
    "_google_auth_redirect",
    "_apple_auth_redirect",
}
CONSTANTS = {
    "_LOOPBACK_HOSTNAMES",
    "_DEFAULT_MOBILE_REDIRECT",
    "_FORBIDDEN_REDIRECT_SCHEMES",
    "_APP_REDIRECT_SCHEME",
    "_ASCII_LETTERS",
    "_ASCII_ALNUM",
    "_PKCE_ALLOWED_CHARS",
    "_PKCE_MIN_LENGTH",
    "_PKCE_MAX_LENGTH",
    "_OAUTH_ERROR_CODES",
}


def load_helpers() -> dict:
    tree = ast.parse(AUTH.read_text(encoding="utf-8"))
    keep = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in PURE:
            keep.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in CONSTANTS for t in node.targets):
            keep.append(node)
    namespace: dict = {}
    exec(  # noqa: S102 - executes the repository's own helper source
        "import base64, hashlib, hmac, json, os\n"
        "from typing import Any, Dict, Optional, cast\n"
        "from urllib.parse import quote, urlencode, urlparse, urlsplit, urlunsplit\n"
        "from fastapi import HTTPException\n"
        "from fastapi.responses import RedirectResponse\n",
        namespace,
    )
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(AUTH), "exec"), namespace)  # noqa: S102
    return namespace


def outcome(fn, *args):
    from fastapi import HTTPException

    try:
        value = fn(*args)
    except HTTPException as exc:
        return {"ok": False, "status": exc.status_code, "detail": exc.detail}
    return {"ok": True, "value": value}


REDIRECTS = [
    "",
    "omi://auth/callback",
    "OMI://auth/callback",
    "omi-computer://auth/callback",
    "omi-computer-dev://auth/callback",
    "com.omi.app://auth/callback",
    "omi-fix-rewind://auth/callback",
    "omi-beta://auth/callback",
    "example-unlisted://auth/callback",
    "omi:auth/callback",
    "omi:///auth/callback",
    "omi://auth/callback?x=1",
    "omi://auth/callback?x=1#frag",
    "omi://auth/callback#frag",
    "omi://auth/callback?",
    "omi://auth/callback#",
    "omi:",
    "http://localhost/callback",
    "http://localhost",
    "http://LOCALHOST:8080/callback",
    "HTTP://localhost:8080/callback",
    "http://localhost:51000/callback",
    "http://127.0.0.1:51000/callback",
    "http://127.0.0.1:51000/callback?next=%2Fhome",
    "http://[::1]:51000/callback",
    "http://[::1]/callback",
    "http://localhost:0/callback",
    "http://localhost:65535/callback",
    "http://localhost:65536/callback",
    "http://localhost:/callback",
    "http://localhost:80a/callback",
    "http://localhost./callback",
    "http://localhost.example.test/callback",
    "http://127.0.0.2/callback",
    "http://127.1/callback",
    "http://[::2]/callback",
    "http://[0:0:0:0:0:0:0:1]/callback",
    "http://example.test/callback",
    "http://user@localhost/callback",
    "http://user:pw@localhost/callback",
    "http://example.test@localhost/callback",
    "http://localhost@example.test/callback",
    "http://example.test\\@localhost/callback",
    "http://localhost\\@example.test/callback",
    "http://localhost\\.example.test/callback",
    "http:/localhost/callback",
    "http:localhost/callback",
    "http:///callback",
    "https://example.test/callback",
    "https://localhost/callback",
    "javascript:alert(1)",
    "JavaScript:alert(1)",
    "data:text/html,x",
    "vbscript:x",
    "file:///etc/hosts",
    "blob:x",
    "filesystem:x",
    "about:blank",
    "://auth/callback",
    "/auth/callback",
    "auth/callback",
    "1omi://auth/callback",
    "o mi://auth/callback",
    " omi://auth/callback",
    "omi://auth/callback ",
    "omi://auth/call back",
    "\tomi://auth/callback",
    "om\ni://auth/callback",
    "omi://auth/callback\n",
    "omi://auth/c\u00e4llback",
    "\u00f1omi://auth/callback",
    "omi://auth/callback\x00",
    "omi://auth/callback\x7f",
    "omi+x-y.z://auth/callback",
    "omi_x://auth/callback",
]

CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"  # RFC 7636 appendix B
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"

CHALLENGES = [
    [None, None],
    ["", "S256"],
    [CHALLENGE, None],
    [CHALLENGE, ""],
    [CHALLENGE, "S256"],
    [CHALLENGE, "s256"],
    [CHALLENGE, " S256 "],
    [CHALLENGE, "plain"],
    [CHALLENGE, "S512"],
    [CHALLENGE[:42], "S256"],
    ["a" * 43, "S256"],
    ["a" * 128, "S256"],
    ["a" * 129, "S256"],
    ["a" * 42 + "=", "S256"],
    ["a" * 42 + "+", "S256"],
    ["a" * 42 + "/", "S256"],
    ["a" * 42 + " ", "S256"],
    ["a" * 42 + "\u00e9", "S256"],
    ["A-Z._~" + "a" * 40, "S256"],
]

VERIFIERS = [
    [VERIFIER, CHALLENGE, "S256"],
    [VERIFIER, CHALLENGE, "s256"],
    [None, CHALLENGE, "S256"],
    ["", CHALLENGE, "S256"],
    [VERIFIER[:42], CHALLENGE, "S256"],
    [VERIFIER + "!", CHALLENGE, "S256"],
    ["a" * 129, CHALLENGE, "S256"],
    [VERIFIER[:-1] + "l", CHALLENGE, "S256"],
    ["a" * 43, CHALLENGE, "S256"],
    [VERIFIER, None, "S256"],
    [VERIFIER, CHALLENGE, None],
    [VERIFIER, CHALLENGE, "plain"],
    [VERIFIER, VERIFIER, "S256"],
    [VERIFIER, CHALLENGE + "A", "S256"],
    [VERIFIER, CHALLENGE.lower(), "S256"],
]

STATES = [
    None,
    "",
    "flow-1",
    "flow-1|client-state",
    "|client-state",
    "a|b|c",
    "x" * 64,
    "x" * 65,
    "x" * 70 + "|tail",
    "\u00e9" * 70,
    "\U0001f600" * 70,
]

CALLBACK_URLS = [
    ["omi://auth/callback", "code-1", None],
    ["omi://auth/callback", "code-1", ""],
    ["omi://auth/callback", "code-1", "state-1"],
    ["omi://auth/callback", "code-1", "a b&c=d+e/f?g#h%i"],
    ["omi://auth/callback", "code-1", "\u00e9\U0001f600"],
    ["OMI://auth/callback", "code-1", "s"],
    ["omi:auth/callback", "code-1", "s"],
    ["omi://auth/callback?x=1", "code-1", "s"],
    ["omi://auth/callback?x=1#frag", "code-1", "s"],
    ["omi://auth/callback#frag", "code-1", "s"],
    ["omi://auth/callback?", "code-1", "s"],
    ["omi://auth/callback#", "code-1", "s"],
    ["omi://auth/callback?a=b?c#d#e", "code-1", "s"],
    ["omi://auth", "code-1", "s"],
    ["omi:", "code-1", "s"],
    ["omi-beta://auth/callback", "code-1", "s"],
    ["http://localhost:51000/callback", "code-1", "s"],
    ["http://localhost", "code-1", "s"],
    ["http://LOCALHOST:8080/callback", "code-1", "s"],
    ["HTTP://localhost:8080/callback", "code-1", "s"],
    ["http://127.0.0.1:51000/callback?next=%2Fhome", "code-1", "s"],
    ["http://[::1]:51000/callback", "code-1", "s"],
    ["http://localhost?x=1", "code-1", "s"],
    ["http://localhost#frag", "code-1", "s"],
]

PROVIDER_ERRORS = [
    "access_denied",
    "ACCESS_DENIED",
    " access_denied ",
    "access denied",
    "server_error",
    "temporarily_unavailable",
    "invalid_request",
    "invalid_scope",
    "unauthorized_client",
    "unsupported_response_type",
    "user_cancelled_authorize",
    "x" * 100,
    "<script>",
]

APPLE_USERS = [
    None,
    "",
    "{}",
    '{"name": {"firstName": "Ada", "lastName": "Lovelace"}}',
    '{"name": {"firstName": " Ada ", "lastName": ""}}',
    '{"name": {"lastName": "Lovelace"}}',
    '{"name": {"firstName": "", "lastName": ""}}',
    '{"name": {}}',
    '{"name": null}',
    '{"email": "synthetic@example.test"}',
    "null",
    "[]",
    "5",
    '"text"',
    "not json",
    '{"name": "Ada"}',
    '{"name": {"firstName": "\u00c5sa", "lastName": "\u00d6berg"}}',
]

AUTHORIZE = [
    {"client_id": "client-test.apps.example", "base": "https://api.example.test", "sid": "11111111-2222-4333-8444-555555555555"},
    {"client_id": "client id+test/x", "base": "http://localhost:8080", "sid": "s id&x=1"},
    {"client_id": "com.example.signin", "base": "https://api.example.test/base path", "sid": "sid#frag"},
]

JS_STRINGS = [
    "",
    "plain",
    "quote\"back\\slash",
    "</script><script>alert(1)</script>",
    "a&b'c",
    "line\nbreak\ttab\rcr",
    "\x00\x01\x1f\x7f",
    "\x08\x0c",
    "\u00e9\u2028\u2029\uffff",
    "\U0001f600",
    "omi://auth/callback?code=c&state=s",
]

PAGES = [
    {"code": "code-1", "state": "", "redirect_uri": "omi://auth/callback"},
    {"code": "code-1", "state": "state-1", "redirect_uri": "omi://auth/callback"},
    {"code": "c\"<>&'", "state": "</script>&'\"\u00e9", "redirect_uri": "omi://auth/callback?x=\"<>&'"},
    {"code": "code-1", "state": "s", "redirect_uri": "http://localhost:51000/callback"},
]


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def authorize_vectors(ns: dict) -> list:
    out = []
    for row in AUTHORIZE:
        os.environ["GOOGLE_CLIENT_ID"] = row["client_id"]
        os.environ["APPLE_CLIENT_ID"] = row["client_id"]
        os.environ["BASE_API_URL"] = row["base"]
        google = run(ns["_google_auth_redirect"](row["sid"])).headers["location"]
        select = run(ns["_google_auth_redirect"](row["sid"], select_account=True)).headers["location"]
        apple = run(ns["_apple_auth_redirect"](row["sid"])).headers["location"]
        out.append({**row, "google": google, "google_select_account": select, "apple": apple})
    return out


def page_vectors(ns: dict) -> list:
    import jinja2

    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES)), autoescape=True)  # Starlette's defaults
    template = env.get_template("auth_callback.html")
    out = []
    for row in PAGES:
        url = ns["_build_callback_redirect_url"](row["redirect_uri"], row["code"], row["state"])
        html = template.render(code=row["code"], state=row["state"] or "", redirect_uri=row["redirect_uri"], redirect_url=url)
        out.append({**row, "redirect_url": url, "html": html})
    return out


def js_vectors() -> list:
    from jinja2.utils import htmlsafe_json_dumps
    from markupsafe import escape

    return [{"in": s, "js": str(htmlsafe_json_dumps(s)), "html": str(escape(s))} for s in JS_STRINGS]


def go_literal(text: str) -> str:
    """A Go expression for text, using raw strings and splicing backticks in."""
    parts = text.split("`")
    return ' + "`" + '.join("`" + p + "`" for p in parts)


def write_pages() -> None:
    callback = (TEMPLATES / "auth_callback.html").read_text(encoding="utf-8")
    expired = (TEMPLATES / "auth_link_expired.html").read_text(encoding="utf-8")
    # Jinja drops one trailing newline (keep_trailing_newline is off in Starlette's environment).
    callback = callback[:-1] if callback.endswith("\n") else callback
    expired = expired[:-1] if expired.endswith("\n") else expired
    marks = [
        "{{ redirect_url | default('#') }}",
        "{{ code | tojson }}",
        "{{ state | tojson }}",
        "{{ (error if error is defined else '') | tojson }}",
        "{{ redirect_url | default('') | tojson }}",
    ]
    segments = []
    rest = callback
    for mark in marks:
        head, found, rest = rest.partition(mark)
        if not found:
            raise SystemExit(f"auth_callback.html no longer contains {mark!r}: port the template change by hand")
        segments.append(head)
    segments.append(rest)
    if "{{" in "".join(segments) or "{%" in "".join(segments) or "{{" in expired or "{%" in expired:
        raise SystemExit("a template has an expression this generator does not know: port the change by hand")
    commit = subprocess.run(
        ["git", "-C", str(ROOT), "log", "-1", "--format=%H", "--", "backend/templates"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    names = ["callbackHead", "callbackAfterHref", "callbackAfterCode", "callbackAfterState", "callbackAfterError", "callbackTail"]
    lines = [
        "// Code generated by testdata/gen_vectors.py from backend/templates. DO NOT EDIT.",
        f"// Templates last changed at {commit}.",
        "",
        "package rules",
        "",
        "// The literal text of auth_callback.html between its five expressions, and all of",
        "// auth_link_expired.html, each without the one trailing newline Jinja drops.",
        "const (",
    ]
    for name, segment in zip(names, segments):
        lines.append(f"\t{name} = {go_literal(segment)}")
    lines.append(f"\tlinkExpiredPage = {go_literal(expired)}")
    lines.append(")")
    (HERE.parent / "pages_text.go").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    ns = load_helpers()
    vectors = {
        "python_source": "backend/routers/auth.py",
        "redirect": [{"in": u, **outcome(ns["_validate_redirect_uri"], u)} for u in REDIRECTS],
        "challenge": [{"challenge": c, "method": m, **outcome(ns["_validate_pkce_challenge"], c, m)} for c, m in CHALLENGES],
        "verifier": [
            {"verifier": v, "challenge": c, "method": m, **outcome(ns["_verify_pkce_code_verifier"], v, c, m)}
            for v, c, m in VERIFIERS
        ],
        "flow_id": [{"state": s, "flow_id": ns["_auth_flow_id_from_state"](s)} for s in STATES],
        "callback_url": [
            {"redirect_uri": r, "code": c, "state": s, "url": ns["_build_callback_redirect_url"](r, c, s)}
            for r, c, s in CALLBACK_URLS
        ],
        "provider_error": [{"in": e, "bounded": ns["_bounded_provider_error"](e)} for e in PROVIDER_ERRORS],
        "apple_user": [{"in": u, "name": ns["_parse_apple_user_name"](u)} for u in APPLE_USERS],
        "authorize": authorize_vectors(ns),
        "js": js_vectors(),
        "pages": page_vectors(ns),
    }
    (HERE / "vectors.json").write_text(json.dumps(vectors, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    write_pages()


if __name__ == "__main__":
    main()
