"""Local D4 fixtures. Expectations come from Python vectors and source, never apid."""
import ast
import base64
import http.client
import json
import os
import select
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

PROJECT = "demo-parity-one"
KEY = "parity-local-only-fake-key"
API = Path("internal/api")
ROUTERS = Path("../backend/routers")
VECTORS = json.loads((API / "updates/rules/testdata/vectors.json").read_text())


def local_port(address):
    host, port = address.split(":")
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("private emulator required")
    return int(port)


def field(value):
    if isinstance(value, list):
        return {"arrayValue": {"values": [field(item) for item in value]}}
    if isinstance(value, bool):
        return {"booleanValue": value}
    return {"stringValue": value}


def seed():
    fs = http.client.HTTPConnection("127.0.0.1", local_port(os.environ["FIRESTORE_EMULATOR_HOST"]), timeout=10)

    def put(path, **values):
        body = {"fields": {k: field(v) for k, v in values.items()}}
        fs.request("PATCH", f"/v1/projects/{PROJECT}/databases/(default)/documents/{path}",
                   json.dumps(body), {"Content-Type": "application/json"})
        response = fs.getresponse()
        if response.status != 200:
            raise RuntimeError(response.read())
        response.read()

    def redis(*args):
        result = subprocess.check_output(
            ["redis-cli", "-h", "127.0.0.1", "-p", str(local_port(os.environ["REDIS_TEST_ADDR"])), *args],
            env={**os.environ, "REDISCLI_AUTH": os.environ["REDIS_TEST_PASSWORD"]}, text=True)
        if result.strip() not in ("OK", "1", "2"):
            raise RuntimeError(result)

    for uid in ("empty", "single", "many", "deleted", "locked", "malformed"):
        put("users/" + uid, uid=uid)
    put("account_deletions/deleted", wipe_status="pending")
    put("testers/single", uid="single")
    for uid in ("locked", "deleted"):
        put("plugins_data/" + uid, uid=uid, id=uid, name=uid, private=uid == "locked", approved=True,
            category="other", author="Example", description="Fixture", image="local", capabilities=["chat"])
    put("plugins_data/malformed", id="malformed", approved=True, private=False)
    put("trends/example", category="company", id="example")
    put("trends/example/topics/a", topic="Apple", memory_ids=["one", "two"])
    put("trends/example/topics/b", topic="Adobe")
    put("trends/example/topics/c", memory_ids=[])
    fs.close()
    redis("SADD", "users:single:enabled_plugins", "1")
    redis("SADD", "users:many:enabled_plugins", "1", "2")
    for feed in ("desktop", "omi"):
        # Both stores read this cache before any GitHub lookup.
        key = base64.b64encode(("github_releases_" + feed).encode()).decode()
        redis("SET", "cache:" + key, json.dumps(VECTORS["release_sets"][0] if feed == "omi" else []))


def cases():
    rows = []

    def add(path, body, status=200, *, uid=None, query=None, cache="", method="GET", media="application/json"):
        headers = {}
        if uid:
            headers["Authorization"] = "Bearer " + KEY + uid
        if path.startswith("/v2/desktop/releases/"):
            headers["Secret-Key"] = KEY
        request = dict(method=method, path=path, query=query or {}, headers=headers)
        rows.append((request, (status, body, cache, media)))

    # routers/desktop_core.py and the retired VM status contract.
    for path in ("/", "/health"):
        add(path, dict(status="healthy", service="omi-desktop-backend", version="0.1.0",
                       chat_contract_version="1", runtime_implementation="python", backend_release_sha=None))
    add("/ready", dict(status="ready", service="omi-desktop-backend", redis={"status": "ready"}))
    add("/.well-known/apple-developer-domain-association.txt", "", media="text/plain; charset=utf-8")
    add("/v2/agent/status", None)

    # routers/other.py, metrics.py, retired_app_client_contracts.py, omi_flags.py and database/trends.py.
    for method in ("GET", "HEAD"):
        add("/v1/health", {"status": "ok"}, method=method)
    add("/metrics", {"detail": "Unauthorized"}, 401)
    for suffix in ("jit/knowledge-ledger/mirror-snapshot", "jit/knowledge-ledger/prompt-snapshot",
                   "jit/rollout-decision", "jit/trigger-snapshot", "frame-requests/temporary/old-request/image"):
        add("/v1/" + suffix, {"detail": {"error": "feature_retired"}}, 410, uid="empty", cache="no-store")
    add("/v1/flags", {"version": None, "flags": []}, uid="empty", query={"surface": "mobile"})
    add("/v1/trends", [dict(id="example", category="company", topics=[
        dict(topic="Apple", memories_count=2), dict(topic="Adobe", memories_count=0)])])
    validation = json.loads((API / "edge/rules/testdata/validation.json").read_text())
    for row in validation["get"]:
        query = dict(row["query"])
        if row["status"] == 422 and len(query) == len(row["query"]):
            # gen_validation.errors records only four fields. Restore Pydantic's
            # constraint metadata from the Python Query declarations.
            for issue in row["errors"]:
                kind = issue["type"]
                if kind == "literal_error":
                    issue["ctx"] = {"expected": issue["msg"].removeprefix("Input should be ")}
                elif kind in ("greater_than_equal", "less_than_equal"):
                    bound = "ge" if kind == "greater_than_equal" else "le"
                    issue["ctx"] = {bound: int(issue["msg"].split()[-1])}
                elif kind == "string_too_long":
                    issue["ctx"] = {"max_length": 1024}
            add(row["path"], {"detail": row["errors"]}, 422, uid="empty", query=query)

    # routers/apps.py static lists and Pydantic defaults.
    routes = ast.parse((ROUTERS / "apps.py").read_text())
    for node in routes.body:
        if isinstance(node, ast.FunctionDef) and node.name in (
                "get_app_categories", "get_app_capabilities", "get_notification_scopes", "get_payment_plans_v1"):
            options = ast.literal_eval(node.body[-1].value)
            if node.name == "get_app_capabilities":
                for option in options:
                    for key in ("triggers", "actions", "scopes"):
                        option.setdefault(key, [])
            add(ast.literal_eval(node.decorator_list[0].args[0]), options)
    add("/v1/app/plans", [{"title": "Monthly Recurring", "id": "monthly_recurring"}], uid="empty")
    for path in ("apps", "apps/popular"):
        add("/v1/" + path, [], uid="empty")
    add("/v1/approved-apps", [])
    for uid, ids in (("empty", []), ("single", ["1"]), ("many", ["1", "2"])):
        add("/v1/apps/enabled", ids, uid=uid)
        add("/v1/apps/tester/check", {"is_tester": uid == "single"}, uid=uid)
    for app in ("missing", "malformed", "deleted", "locked"):
        add("/v1/apps/" + app, {"detail": "App not found"}, 404, uid="empty")
        add("/v1/apps/" + app + "/reviews", [])
    add("/v1/apps/locked", {"detail": "You are not authorized to view this app"}, 403, uid="single")
    add("/v1/apps/enabled", {"detail": dict(code="account_deletion_in_progress", status="pending",
                                          retryable=False)}, 403, uid="deleted")
    # _resolve_current_user_uid rejects a missing header before query validation.
    protected = {req["path"] for req, _ in rows if "Authorization" in req["headers"]}
    for path in sorted(protected | {"/v2/apps/search"}):
        add(path, {"detail": "Authorization header not found"}, 401)
    pagination = dict(total=0, count=0, offset=0, limit=20, hasNext=False, hasPrevious=False, links=None)
    capability = dict(id="chat", title="Chat Assistants")
    catalog = dict(data=[], groups=[], capability=capability, category=None)
    add("/v2/apps", dict(**catalog, pagination=dict(pagination, links=dict(next=None, previous=None)),
                         meta=None), query={"capability": "chat"})
    add("/v2/apps/capability/chat/grouped", dict(**catalog, pagination=None, meta=dict(
        totalApps=0, groupCount=0, capabilities=[], offset=None, limit=None)))
    add("/v2/apps/search", dict(data=[], pagination=pagination, filters=dict(
        query=None, category=None, rating=None, capability=None, sort="name", my_apps=None,
        installed_apps=None)), uid="empty")

    for row in VECTORS["firmware"]:
        if row["releases"] == 0 and not row["uid"] and not row["headers"]:
            params = dict(row["params"])
            if row["route"] == "latest":
                params.update(hardware_revision="1", manufacturer_name="Example")
            want = row["want"]
            body = want["body"] if "body" in want else {"detail": want["detail"]}
            add("/v2/firmware/" + row["route"], body, want["status"], query=params)
    for row in VECTORS["desktop"]:
        if row["mode"] != "primary" or row["pointers"] or VECTORS["release_sets"][row["releases"]]:
            continue
        route = row["route"]
        path = {"download_latest": "download/latest", "download_windows": "download/windows",
                "appcast": "appcast.xml", "feed": "update-feed/windows", "download_beta": "download/beta"}[route]
        params = {k: v for k, v in row["params"].items() if v is not None}
        add("/v2/desktop/" + path, {"detail": row["want"]["detail"]}, row["want"]["status"],
            query=params, cache="no-store" if route == "feed" else "")
    add("/v2/desktop/download/beta", {"detail": "No live desktop releases found for platform: macos"}, 404)
    add("/v2/desktop/update-policy", VECTORS["policies"][0]["want"])
    for suffix in ("missing", "missing/bad"):
        add("/v2/desktop/previews/" + suffix, {"detail": "Preview not found"}, 404)
    add("/v2/desktop/releases/missing", {"detail": "desktop release manifest not found"}, 404)
    return rows


def replay(rows):
    def key(method, path, query, headers):
        return method, path, tuple(sorted(query)), headers.get("Authorization"), headers.get("Secret-Key")

    table = {key(r["method"], r["path"], r["query"].items(), r["headers"]): want for r, want in rows}
    if len(table) != len(rows):
        raise ValueError("duplicate fixture")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            match = key(self.command, url.path, parse_qsl(url.query, keep_blank_values=True), self.headers)
            if match not in table:
                self.send_error(501)
                return
            status, body, cache, media = table[match]
            self.send_response(status)
            self.send_header("Content-Type", media)
            if cache:
                self.send_header("Cache-Control", cache)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write((json.dumps(body) if media == "application/json" else body).encode())

        do_HEAD = do_GET

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(work, out, units):
    seed()
    rows = cases()
    cases_file = work / "cases.json"
    cases_file.write_text(json.dumps([request for request, _ in rows]))
    config = dict(FIRESTORE_EMULATOR_HOST=os.environ["FIRESTORE_EMULATOR_HOST"], FIRESTORE_PROJECT=PROJECT,
                  REDIS_DB_HOST="127.0.0.1", REDIS_DB_PORT=str(local_port(os.environ["REDIS_TEST_ADDR"])),
                  REDIS_DB_PASSWORD=os.environ["REDIS_TEST_PASSWORD"], ADMIN_KEY=KEY, ADMIN_KEY_AUTH_ENABLED="true")
    with replay(rows) as reference, (work / "apid.log").open("w") as log:
        with subprocess.Popen([work / "apid", "--mode=read-only", "--allowlist=" + units,
                               "--listen=127.0.0.1:0", "--ops-listen=127.0.0.1:0"],
                              env=config, stderr=log, stdout=subprocess.PIPE, text=True) as server:
            try:
                # apid prints its bound address once both listeners have opened.
                if not select.select([server.stdout], [], [], 35)[0]:
                    raise RuntimeError("apid startup timeout")
                address = server.stdout.readline().strip()
                if not address:
                    raise RuntimeError((work / "apid.log").read_text())
                port = local_port(address)
                return subprocess.call([work / "apiddiff", "--require-coverage", "--manifest", work / "routes.json",
                                        "--cases", cases_file, "--concurrency=1", "--json-out", out,
                                        "--python-base", f"http://127.0.0.1:{reference.server_port}",
                                        "--go-base", f"http://127.0.0.1:{port}"])
            finally:
                server.terminate()


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), *sys.argv[2:]))
