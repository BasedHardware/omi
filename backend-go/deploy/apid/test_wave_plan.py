"""Run with pytest from backend-go. Requires Helm and PyYAML.

Domain-unit waves: whole read-only units move 0 -> 10 -> 100 with an instant inverse to 0.
"""

from copy import deepcopy
import json
import re
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import canary  # noqa: E402
import wave_plan  # noqa: E402


@pytest.fixture(autouse=True)
def nothing_graduated(monkeypatch, request):
    """Plans below walk the stage mechanics of an ungraduated wave; the GRADUATED tests see the
    contract's own markers."""
    if request.node.originalname not in GRADUATED:
        monkeypatch.setattr(wave_plan, "graduated", lambda w: [])
        monkeypatch.setitem(canary.CONTRACT, "graduated", False)


GRADUATED = {"test_a_wave_with_a_graduated_route_never_goes_below_100",
             "test_a_wave_without_graduated_routes_keeps_its_inverse"}
REAL_TRAFFIC = {"test_each_wave_needs_half_its_expected_requests_between_the_floor_and_the_ceiling",
                "test_a_wave_below_the_request_floor_needs_a_named_acceptance"}


@pytest.fixture(autouse=True)
def boost_installed(monkeypatch, request):
    """Plans below assume the prod chart passes the incumbent's boost (one test removes it) and
    that every wave clears the request floor (the REAL_TRAFFIC tests use the measured counts)."""
    monkeypatch.setattr(wave_plan, "boost_installed", lambda: True)
    if request.node.originalname not in REAL_TRAFFIC:
        monkeypatch.setattr(wave_plan, "low_traffic", lambda w: False)


DIGEST = "sha256:" + "a" * 64
REVISION = "a" * 40
NAMES = [w["name"] for w in wave_plan.CONTRACT["waves"]]
REAL_INSTALL = wave_plan.apid_install_drift
# Waves path rules can hold. The poll waves select requests by query, which needs route rules.
PATH_NAMES = [w["name"] for w in wave_plan.CONTRACT["waves"] if "incumbentBackendService" not in w and not w.get("guards")
              and not any(wave_plan.predicates(r) for r in w["routes"])
              and all(wave_plan.urlmap.path_rule_expressible(p) for p in wave_plan.paths(w))]
LISTEN = canary.ROOT + "custom-domains-api-omi-me-backend-listen-49a4-be"
SYNC = canary.ROOT + "custom-domains-api-omi-me-backend-sync-49a4-be"


# --- Contract --------------------------------------------------------------------------------

def test_contract_stages_and_inverse():
    assert wave_plan.STAGES == (0, 10, 100) and wave_plan.CONTRACT["inverseWeight"] == 0
    # Same SLO limits as the update-policy canary; content types vary across a wave and parity
    # compares them against Python instead.
    assert wave_plan.SLO == {**canary.CONTRACT["slo"], "requiredHeaders": {}}
    # The receipts long poll holds its answers ~20 s by design (#28598); it takes the default
    # stages like every wave (no extra 50% rung, ruling: R-20261215-01).
    w = wave_plan.wave("receipts-wait")
    assert wave_plan.stages(w) == (0, 10, 100) and wave_plan.stages(wave_plan.wave("2D")) == (0, 10, 100)
    assert wave_plan.slo(w) == {**wave_plan.SLO, "minCanaryRequests": 116, "maxP99Ms": 25000, "maxPodRestarts": 0,
                                "maxMemoryRatio": 0.8}


def test_waves_are_disjoint_cumulative_and_leave_the_canary_path_alone():
    seen, previous = set(), set()
    for w in wave_plan.CONTRACT["waves"]:
        paths = set(wave_plan.paths(w))
        overlap = {"D1": set(wave_plan.paths(wave_plan.wave("P2"))), "mcp-read-post": {"/v1/mcp", "/v1/mcp/sse"}}
        assert paths & seen == overlap.get(w["name"], set())
        assert canary.PATH not in paths
        seen |= paths
        allow = w["allowlist"]
        assert allow[:2] == ["desktop", "updates"] and len(set(allow)) == len(allow)
        assert previous <= set(allow), "a later wave keeps every unit an earlier wave loaded"
        previous = set(allow)
        assert {r["unit"] for r in w["routes"]} <= set(allow)
        for r in w["routes"]:
            assert r["method"] in ("GET", "HEAD", "POST") or (
                w["name"] == "mcp-hosted" and r["method"] == "DELETE" and r["pattern"] in ("/v1/mcp", "/v1/mcp/sse"))
            if w["name"] == "status-poll":
                assert r["urlPath"] == "^/v2/sync-local-files/bp_go_[a-f0-9]+$"
            elif "{" in r["pattern"] and "urlPath" in r:
                assert r["urlPath"].endswith("*") and r["pattern"].startswith(r["urlPath"][:-1])
            else:
                assert "urlPath" not in r  # an exact path, or a template route rules hold itself


def test_wave_2a_needs_no_new_unit_or_permission():
    w = wave_plan.wave("2A")
    assert w["allowlist"] == ["desktop", "updates"] and w["iam"] == [] and w["env"] == []
    assert [e["name"] for e in w["secretEnv"]] == ["GITHUB_TOKEN"]


def test_wave_2d_loads_no_new_unit_secret_or_env():
    w, before = wave_plan.wave("2D"), wave_plan.wave("2C")
    assert {k: w[k] for k in ("allowlist", "secretEnv", "env")} == {k: before[k] for k in ("allowlist", "secretEnv", "env")}
    assert {r["method"] for r in w["routes"]} == {"POST"}


def test_receipts_wait_adds_only_its_unit_and_the_iam_database_login():
    w, before = wave_plan.wave("receipts-wait"), wave_plan.wave("2D")
    assert w["allowlist"] == [*before["allowlist"], "synchttp-receipts-wait"] and w["secretEnv"] == before["secretEnv"]
    added = {e["name"]: e["value"] for e in w["env"] if e not in before["env"]}
    assert added == {"APID_DATABASE_URL": "postgres://apid-runtime%40based-hardware.iam@172.25.29.2:5432/workerd?sslmode=require",
                     "APID_DATABASE_IAM_AUTH": "true"}
    assert [wave_plan.route_key(r) for r in w["routes"]] == ["POST /v2/sync-local-files/receipts/wait"]


def test_wave_2e_moves_only_reads_and_adds_only_the_folders_and_memories_units():
    w, before = wave_plan.wave("2E"), wave_plan.wave("user-migration")
    assert NAMES[-7:] == ["2E", "D1", "sync-upload", "mcp-hosted", "held-manifest", "mcp-read-post", "developer-cards"]  # appended in order: every earlier wave keeps its route-rule priority
    assert w["allowlist"] == [*before["allowlist"], "folders", "memories"]
    assert w["secretEnv"] == before["secretEnv"] and w["env"] == before["env"]
    assert {r["method"] for r in w["routes"]} == {"GET"} and len(w["routes"]) == 25
    # Templates are pathTemplateMatch (one segment); these Python GET literals (and 2B fallback
    # literals when 2B rolls back to 0) sit under them.
    assert [wave_plan.route_key(g) for g in w["guards"]] == [
        "GET /v1/goals/all", "GET /v1/goals/suggest", "GET /v1/goals/advice",
        "GET /v1/announcements/all", "GET /v1/announcements/changelogs",
        "GET /v1/announcements/features", "GET /v1/announcements/general",
        "GET /v1/announcements/pending", "GET /v1/candidates/control",
        "GET /v1/candidates/migrate-staged"]


# --- Chart -----------------------------------------------------------------------------------

PROD_INSTALL = ["-f", str(HERE / "values-prod.yaml"), "--set-string", f"image.digest={DIGEST}",
                "--set", "canary.weight=0", "--set", "trafficEnabled=false"]


def render(*options):
    data = subprocess.check_output(["helm", "template", "dark", HERE, *options])
    return {o["kind"]: o for o in yaml.safe_load_all(data) if o}


def refuses(*options):
    return subprocess.run(["helm", "template", "dark", HERE, *options], capture_output=True).returncode != 0


def container(objects):
    (c,) = objects["Deployment"]["spec"]["template"]["spec"]["containers"]
    return c


def wave_values(tmp_path, name, **changes):
    values = {"canary": {**wave_plan.values(name), **changes}}
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump(values))
    return ["-f", str(path)]


@pytest.mark.parametrize("name", NAMES)
def test_each_wave_renders_on_the_prod_values(tmp_path, name):
    options = [*PROD_INSTALL[:2], *wave_values(tmp_path, name), *PROD_INSTALL[2:]]
    subprocess.run(["helm", "lint", HERE, *options], check=True)
    objects = render(*options)
    w = wave_plan.wave(name)
    c = container(objects)
    assert c["args"][1] == "--allowlist=" + ",".join(w["allowlist"])
    env = {v["name"]: v for v in c["env"]}
    for e in w["secretEnv"]:
        assert env[e["name"]]["valueFrom"] == {"secretKeyRef": {"name": e["secret"], "key": e["key"]}}
    for e in w["env"]:
        assert env[e["name"]]["value"] == e["value"]
    # Loading units changes nothing the release workflow pins.
    route = json.loads(objects["ConfigMap"]["data"]["route.json"])
    assert route["weight"] == 0 and route["path"] == canary.PATH


def test_prod_values_load_held_manifest_and_mcp_hosted_after_sync_upload_at_weight_zero():
    before = wave_plan.values("D1")
    upload = wave_plan.values("sync-upload")
    assert "synchttp-upload" not in before["allowlist"]
    assert upload["allowlist"] == [*before["allowlist"], "synchttp-upload"]
    hosted = wave_plan.values("mcp-hosted")
    origin = {"name": "APID_MCP_FALLBACK_ORIGIN", "value": "https://backend-integration-hhibjajaja-uc.a.run.app"}
    assert hosted == {**upload, "allowlist": [*upload["allowlist"], "mcp-hosted"], "env": [origin, *upload["env"]]}
    held = wave_plan.values("held-manifest")
    assert held == {**hosted, "allowlist": [*hosted["allowlist"], "synchttp-held-manifest"]}
    expected = wave_plan.values("mcp-read-post")
    assert expected["allowlist"] == held["allowlist"]
    assert expected["env"] == held["env"]
    cursor = {"name": "MEMORY_V3_CURSOR_SECRET", "secret": "prod-omi-backend-secrets", "key": "MEMORY_V3_CURSOR_SECRET"}
    assert expected["secretEnv"].count(cursor) == 1
    assert [e for e in expected["secretEnv"] if e != cursor] == held["secretEnv"]
    cards = wave_plan.values("developer-cards")
    assert cards == {**expected, "allowlist": [*expected["allowlist"], "developer-cards"]}
    expected = cards
    values = yaml.safe_load((HERE / "values-prod.yaml").read_text())["canary"]
    assert {k: values[k] for k in ("allowlist", "secretEnv", "env")} == expected
    manifest = subprocess.check_output(["helm", "template", "dark", HERE, *PROD_INSTALL], text=True)
    assert wave_plan.manifest_allowlist(manifest) == expected["allowlist"]
    assert values["weight"] == 0
    objects = render(*PROD_INSTALL)
    pod = objects["Deployment"]["spec"]["template"]["spec"]
    c = container(objects)
    assert c["args"][0] == "--mode=routes"
    assert "--routes=/etc/apid/developer-cards.txt" in c["args"]
    assert c["volumeMounts"] == [
        {"name": "migration-routes", "mountPath": "/etc/apid", "readOnly": True},
        {"name": "upload-scratch", "mountPath": "/tmp"},
    ]
    assert pod["volumes"] == [
        {"name": "migration-routes", "configMap": {
            "name": objects["ConfigMap"]["metadata"]["name"],
            "items": [{"key": "developer-cards.txt", "path": "developer-cards.txt"}]}},
        {"name": "upload-scratch", "emptyDir": {"sizeLimit": "256Mi"}},
    ]
    assert objects["ConfigMap"]["data"]["developer-cards.txt"].splitlines() == [
        "POST /v1/users/migration/batch-requests", "POST /v2/sync-local-files", "GET /v1/dev/user/conversations"]


def test_held_manifest_refuses_broader_matches_and_backend_drift():
    w = wave_plan.wave("held-manifest")
    route, = w["routes"]
    assert wave_plan.url_path(route) == "/v2/sync-local-files/held-audio"
    for change in ({"method": "POST"}, {"urlPath": "/v2/sync-local-files/*"}):
        with pytest.raises(ValueError, match="exact GET"):
            wave_plan.url_path({**route, **change})
    env = matching_backend(w)
    env["backend-prod-00001"].append({"name": "CORS_ALLOWED_ORIGINS", "value": "*"})
    assert "CORS_ALLOWED_ORIGINS" in wave_plan.backend_drift(w, env)[0][0]


@pytest.mark.parametrize("wave", ["held-manifest", "mcp-hosted", "mcp-read-post"])
@pytest.mark.parametrize("key", ["ACCOUNT_CUTOVER_ENFORCEMENT", "DIRECTORY_ROUTING_MODE"])
def test_single_plane_routes_require_explicit_off_on_every_revision(wave, key):
    w = wave_plan.wave(wave)
    serving = matching_backend(w)
    entries = serving["backend-prod-00001"]
    assert {"name": key, "value": "off"} in entries
    assert not wave_plan.backend_drift(w, serving)[0]
    for value in (None, "on", "new_owners", ""):
        other = [e for e in entries if e["name"] != key]
        if value is not None:
            other.append({"name": key, "value": value})
        problems, _ = wave_plan.backend_drift(w, {**serving, "other": other})
        assert len(problems) == 1 and key in problems[0] and "other" in problems[0]


@pytest.mark.parametrize("wave", ["mcp-hosted", "mcp-read-post"])
def test_integration_limits_reject_overrides(wave):
    w = wave_plan.wave(wave)
    for name in ("RATE_LIMIT_BOOST", "RATE_LIMIT_BOOST_EXEMPT", "RATE_LIMIT_SHADOW_MODE"):
        env = matching_backend(w)
        env["backend-prod-00001"].append({"name": name, "value": "100"})
        problems, _ = wave_plan.backend_drift(w, env)
        assert len(problems) == 1 and name in problems[0]


def test_disabled_chart_ignores_the_wave_values(tmp_path):
    c = container(render(*wave_values(tmp_path, "2C")))
    assert c["args"][1] == "--allowlist=desktop"
    assert {v["name"] for v in c["env"]} == {"OMI_ENV_STAGE", "REDIS_DB_HOST", "REDIS_DB_PORT", "GOMEMLIMIT"}


@pytest.mark.parametrize("changes", [
    {"allowlist": ["desktop"]},  # drops updates
    {"allowlist": ["updates", "edge"]},  # drops desktop
    {"allowlist": ["desktop", "updates", "updates"]},
    {"allowlist": ["desktop", "updates", "integrations"]},  # full-only unit
    {"allowlist": "desktop,updates"},
    {"allowlist": ["desktop", "updates", "review"]},  # review needs ENCRYPTION_SECRET
    {"secretEnv": [{"name": "OPENAI_API_KEY", "secret": "s", "key": "k"}]},
    {"secretEnv": [{"name": "ADMIN_KEY", "secret": "", "key": "ADMIN_KEY"}]},
    {"secretEnv": [{"name": "ADMIN_KEY", "secret": "s", "key": "k"}, {"name": "ADMIN_KEY", "secret": "s", "key": "k"}]},
    {"env": [{"name": "FIRESTORE_PROJECT", "value": "other"}]},
    {"env": [{"name": "REVIEW_SURFACE_MODE", "value": True}]},
    {"allowlist": ["desktop", "updates", "synchttp-status-poll"], "env": []},
    # The receipts unit logs in to Cloud SQL as apid's service account: no password, TLS required.
    {"allowlist": [*wave_plan.wave("receipts-wait")["allowlist"]], "env": []},
    {"env": [{"name": "APID_DATABASE_URL", "value": "postgres://apid-runtime%40based-hardware.iam:pw@10.0.0.1:5432/workerd?sslmode=require"},
             {"name": "APID_DATABASE_IAM_AUTH", "value": "true"}]},
    {"env": [{"name": "APID_DATABASE_URL", "value": "postgres://apid-runtime%40based-hardware.iam@10.0.0.1:5432/workerd?sslmode=disable"},
             {"name": "APID_DATABASE_IAM_AUTH", "value": "true"}]},
    {"env": [{"name": "APID_DATABASE_URL", "value": "postgres://apid-runtime%40based-hardware.iam@10.0.0.1:5432/workerd"},
             {"name": "APID_DATABASE_IAM_AUTH", "value": "true"}]},
    {"env": [{"name": "APID_DATABASE_URL", "value": "postgres://apid-runtime%40based-hardware.iam@10.0.0.1:5432/workerd?sslmode=require"},
             {"name": "APID_DATABASE_IAM_AUTH", "value": "false"}]},
])
def test_chart_refuses_unreviewed_units_or_env(tmp_path, changes):
    assert refuses(*PROD_INSTALL[:2], *wave_values(tmp_path, "2A", **changes), *PROD_INSTALL[2:])


# --- Audit against route dumps ---------------------------------------------------------------

def dumps():
    apid, python = [], []
    for w in wave_plan.CONTRACT["waves"]:
        for r in w["routes"]:
            apid.append({"unit": r["unit"], "method": r["method"], "path": r["pattern"], "mountable_in_mode": True,
                         "writable": r["unit"] in ("user-migration", "synchttp-upload", "developer-cards")})
            python.append({"method": r["method"], "path": r["pattern"]})
    # apid mounts conversations read-only though no wave routes it (count and hidden-noise-counts left 2C).
    apid.append({"unit": "conversations", "method": "GET", "path": "/v1/conversations/count", "mountable_in_mode": True})
    apid.append({"unit": "insights", "method": "GET", "path": "/v1/knowledge-graph/canonical", "mountable_in_mode": True})
    return apid, python


# These waves must use route rules. Neither owns every method on the path.
MCP_PATH_WARNINGS = [
    f"{wave}: Python {method} {url} shares {url}"
    for wave, methods in (("mcp-hosted", ("POST",)), ("mcp-read-post", ("GET", "HEAD", "DELETE")))
    for method in methods for url in ("/v1/mcp", "/v1/mcp/sse")
]


def test_audit_accepts_matching_dumps():
    problems, unsafe = wave_plan.audit(*dumps())
    assert problems == []
    assert sorted(unsafe) == sorted(MCP_PATH_WARNINGS)


def test_audit_lists_other_methods_that_only_a_path_rule_would_move():
    # On route rules each wave method has its own matchRule, so Python keeps PATCH; a path rule
    # would move it, so the line is informational for route rules and blocks a path-rule plan.
    apid, python = dumps()
    python += [{"method": "PATCH", "path": "/v1/users/profile"}, {"method": "POST", "path": "/v1/daily-summaries/{id}/share"},
               {"method": "DELETE", "path": "/v1/goals/{goal_id}"}]
    problems, unsafe = wave_plan.audit(apid, python)
    assert problems == []
    assert sorted(unsafe) == sorted([*MCP_PATH_WARNINGS, "2B: Python PATCH /v1/users/profile shares /v1/users/profile",
                              "2B: Python POST /v1/daily-summaries/{}/share shares /v1/daily-summaries/*",
                              "2E: Python DELETE /v1/goals/{} shares /v1/goals/{goal_id}"])


@pytest.mark.parametrize(("mutate", "problem"), [
    # A prefix would capture another Python route of a wave method, even on route rules.
    (lambda a, p: p.append({"method": "GET", "path": "/v1/daily-summaries/{id}/raw"}),
     "/v1/daily-summaries/* would also capture Python GET /v1/daily-summaries/{}/raw"),
    (lambda a, p: p.append({"method": "GET", "path": "/v1/action-items/shared/{token}/{rest:path}"}), "would also capture"),
    (lambda a, p: p.remove({"method": "GET", "path": "/v1/trends"}), "Python does not serve GET /v1/trends"),
    # A template takes a literal of its method in that segment unless an earlier wave or a guard does.
    (lambda a, p: p.append({"method": "GET", "path": "/v1/goals/streak"}),
     "/v1/goals/{goal_id} would also capture Python GET /v1/goals/streak"),
    (lambda a, p: a[0].update(mountable_in_mode=False), "is not mountable read-only"),
    (lambda a, p: a[0].update(unit="edge"), "is not mountable read-only"),
])
def test_audit_reports_unsafe_routes(mutate, problem):
    apid, python = dumps()
    mutate(apid, python)
    assert any(problem in line for line in wave_plan.audit(apid, python)[0])


@pytest.mark.parametrize(("template", "prefix", "captured"), [
    ("/v2/sync-local-files/{job_id}", "/v2/sync-local-files/bp_go_", True),  # partial segment
    ("/v2/sync-local-files/{job_id}/release-hold", "/v2/sync-local-files/bp_go_", True),
    ("/v2/sync-local-files/receipts/wait", "/v2/sync-local-files/bp_go_", False),
    ("/v2/sync-local-files", "/v2/sync-local-files/", False),  # `/x/` never matches `/x`
    ("/v1/files/{rest:path}", "/v1/files/a/b/", True),
    ("/v1/apps/{app_id}", "/v1/apps/x/", False),
])
def test_prefix_capture(template, prefix, captured):
    assert wave_plan._captures(template, prefix) is captured


def test_audit_refuses_a_unit_with_no_read_only_route():
    apid, python = dumps()
    apid = [r for r in apid if r["unit"] != "users"]
    problems, _ = wave_plan.audit(apid, python)
    assert "2B: unit users has no read-only route" in problems


# --- URL-map plan ----------------------------------------------------------------------------


# Production backend-p7011d70-43692 and backend-p7233630-41874 at ro-prod 2026-12-15T14:12Z:
# REVIEW_SURFACE_MODE=on. Walks and stage tests plan 2C (review-surface precondition) against it.
OPEN_LOOPS_BACKEND = {"backend-prod-00001": [{"name": "REVIEW_SURFACE_MODE", "value": "on"}]}


CONTRACT_WAVES = {w["name"]: w for w in deepcopy(wave_plan.CONTRACT["waves"])}


def installed_manifest(env):
    """An installed apid release (as `helm get manifest`) whose container carries `env`."""
    import yaml
    return yaml.safe_dump({"kind": "Deployment", "spec": {"template": {"spec": {"containers": [
        {"name": "apid", "args": ["serve", "--allowlist=x"], "env": [{"name": e["name"], "value": e["value"]} for e in env]}]}}}})


def matching_backend(w):
    """A backend revision whose drift-list names hold exactly what each precondition asks."""
    env = {}
    for _, pre in wave_plan.route_preconditions(w):
        rules = pre["backendEnv"]
        apid = {e["name"]: e["value"] for e in w["env"]}
        env.update({n: "false" for n in rules.get("off", [])})
        env.update({n: "off" for n in rules.get("modeOff", [])})
        env.update({n: apid[n] for n in rules.get("sameAsApid", []) if n in apid})
        if "levers" in rules:
            env[rules["levers"]["name"]] = apid.get(rules["levers"]["name"], "")
    return {"backend-prod-00001": [{"name": k, "value": v} for k, v in sorted(env.items())]}


@pytest.fixture(autouse=True)
def contract_waves_read_a_matching_backend(monkeypatch):
    # Walks and stage tests plan the contract's waves against a backend that meets their
    # preconditions; the drift refusals themselves are tested with explicit readings.
    real = wave_plan.backend_drift

    def drift(w, backend_env):
        if backend_env is None and CONTRACT_WAVES.get(w["name"]) == w:
            backend_env = matching_backend(w)
        return real(w, backend_env)
    monkeypatch.setattr(wave_plan, "backend_drift", drift)
    real_install = wave_plan.apid_install_drift

    def install(w, apid_manifest):
        if apid_manifest is None:  # the installed release carries the wave's env (tested directly below)
            apid_manifest = installed_manifest(w["env"])
        return real_install(w, apid_manifest)
    monkeypatch.setattr(wave_plan, "apid_install_drift", install)
    # Its own tests below read the installed release; the others plan routes whose readers are still to come.
    monkeypatch.setattr(wave_plan, "check_deletion_marks", lambda *_: None)


def snapshot(*rules, default=canary.INCUMBENT):
    fixed = [{"paths": ["/v4/listen"], "service": LISTEN}, LIVE_SYNC]
    return {
        "name": "custom-domains-49a4", "fingerprint": "fp",
        "hostRules": [{"hosts": ["api.omi.me"], "pathMatcher": "api"}],
        "pathMatchers": [{"name": "api", "defaultService": default, "pathRules": [*fixed, *rules]}],
    }


def apply(snap, patch):
    assert patch["fingerprint"] == snap["fingerprint"]
    return {**snap, "pathMatchers": patch["pathMatchers"]}


@pytest.mark.parametrize("name", PATH_NAMES)
def test_plan_walks_every_wave_stage_and_back_to_zero(name):
    start = snapshot(canary.rule(100))  # the update-policy canary already serving
    live = start
    st = wave_plan.stages(wave_plan.wave(name))
    for before, after in zip(st, st[1:]):
        live = apply(live, wave_plan.plan(live, name, before, after))
        assert wave_plan.current_weight(live, name) == after
        assert canary.current_weight(live) == 100
        assert apply(live, wave_plan.plan(live, name, after, 0)) == start
    assert live["pathMatchers"][0]["pathRules"][-1] == {"paths": wave_plan.paths(wave_plan.wave(name)), "service": canary.TARGET}


def test_waves_stage_independently(tmp_path):
    live = snapshot()
    for name in PATH_NAMES:
        live = apply(live, wave_plan.plan(live, name, 0, 10))
    live = apply(live, wave_plan.plan(live, "2A", 10, 100))
    assert [wave_plan.current_weight(live, n) for n in PATH_NAMES] == [100] + [10] * (len(PATH_NAMES) - 1)
    live = apply(live, wave_plan.plan(live, "2B", 10, 0))
    assert [wave_plan.current_weight(live, n) for n in PATH_NAMES] == [100, 0] + [10] * (len(PATH_NAMES) - 2)
    # Satisfy upload admission first so the refusal tests path-rule expressiveness.
    options = [*PROD_INSTALL[:2], *wave_values(tmp_path, "developer-cards"), *PROD_INSTALL[2:]]
    upload = subprocess.check_output(["helm", "template", "dark", HERE, *options], text=True)
    for name in set(NAMES) - set(PATH_NAMES):
        assert wave_plan.current_weight(live, name) == 0
        with pytest.raises(ValueError, match="blocked route" if name == "developer-cards" else "cannot express"):
            wave_plan.plan(live, name, 0, 10, apid_timeout_seconds=130, apid_manifest=upload if name in ("sync-upload", "developer-cards") else None)


def test_weighted_wave_rule_splits_between_incumbent_and_apid():
    r = wave_plan.rule(wave_plan.wave("2A"), 10)
    assert r["routeAction"]["weightedBackendServices"] == [
        {"backendService": canary.INCUMBENT, "weight": 90}, {"backendService": canary.TARGET, "weight": 10}]
    assert "/v2/firmware/latest" in r["paths"] and canary.PATH not in r["paths"]


@pytest.mark.parametrize(("start", "frm", "to"), [
    (0, 0, 100),  # skipping a stage
    (0, 0, 1), (0, 0, 50),  # canary-only stages
    (0, 10, 100),  # live stage differs from the declared one
    (100, 100, 10),  # backward but not to the inverse
])
def test_plan_refuses_unreviewed_moves(start, frm, to):
    w = wave_plan.wave("2A")
    live = snapshot(wave_plan.rule(w, start)) if start else snapshot()
    with pytest.raises(ValueError):
        wave_plan.plan(live, "2A", frm, to)


def test_plan_refuses_an_unknown_wave():
    with pytest.raises(ValueError, match="unknown wave"):
        wave_plan.plan(snapshot(), "2Z", 0, 10)


@pytest.mark.parametrize(("name", "extra", "match"), [
    # An existing exact rule for one wave path, to any service: the wave would overwrite it.
    ("2A", {"paths": ["/v2/firmware/latest"], "service": canary.ROOT + "firmware-be"}, "differ from every reviewed stage"),
    ("2A", {"paths": ["/v2/firmware/latest"], "service": canary.INCUMBENT}, "differ from every reviewed stage"),
    # Part of the wave at a stage: drift.
    ("2A", {"paths": ["/v2/firmware/latest"], "service": canary.TARGET}, "differ from every reviewed stage"),
    # A wave path served by another backend through a wildcard (the /v4/listen, sync class).
    ("2A", {"paths": ["/v2/firmware/*"], "service": SYNC}, "does not fall through to the backend incumbent"),
    ("2B", {"paths": ["/v1/frame-requests/*"], "service": LISTEN}, "does not fall through to the backend incumbent"),
    # A live rule under a wave wildcard would be split from it.
    ("2B", {"paths": ["/v1/daily-summaries/x/shared"], "service": canary.INCUMBENT}, "would split"),
    ("2B", {"paths": ["/v1/daily-summaries/*"], "service": canary.INCUMBENT}, "differ from every reviewed stage"),
])
def test_plan_refuses_collisions_with_live_rules(name, extra, match):
    live = snapshot(extra)
    with pytest.raises(ValueError, match=match):
        wave_plan.current_weight(live, name)
    with pytest.raises(ValueError):
        wave_plan.plan(live, name, 0, 10)


def test_plan_refuses_a_map_whose_default_is_not_backend():
    with pytest.raises(ValueError, match="does not fall through"):
        wave_plan.plan(snapshot(default=canary.ROOT + "other"), "2A", 0, 10)


@pytest.mark.parametrize("mutate", [
    lambda s: s.update(fingerprint=""),
    lambda s: s.update(name="other"),
    lambda s: s["pathMatchers"][0].update(routeRules=[{}]),
])
def test_plan_refuses_unexpected_live_maps(mutate):
    live = snapshot()
    mutate(live)
    with pytest.raises(ValueError):
        wave_plan.plan(live, "2A", 0, 10)


# The live api.omi.me matcher (2026-12-15 ro-prod export): the sync service takes the exact
# /v2/sync-local-files (and three other exact or /v1 paths); no rule covers /v2/sync-local-files/*,
# so every other /v2/sync-local-files/... path, receipts/wait included, falls through to backend.
LIVE_SYNC = {"paths": ["/v1/sync-local-files", "/v1/users/migration/batch-requests", "/v1/sync/audio/*",
                       "/v2/sync-local-files"], "service": SYNC}


def live_shaped(*rules):
    return {
        "name": "custom-domains-49a4", "fingerprint": "fp",
        "hostRules": [{"hosts": ["api.omi.me"], "pathMatcher": "api"}],
        "pathMatchers": [{"name": "api", "defaultService": canary.INCUMBENT,
                          "pathRules": [{"paths": ["/v4/listen"], "service": LISTEN}, LIVE_SYNC, *rules]}],
    }


def served_by(snap, path):
    """The URL map's longest-match answer for a path (path rules only, as on api.omi.me)."""
    matcher = snap["pathMatchers"][0]
    best, service = -1, matcher["defaultService"]
    for r in matcher["pathRules"]:
        for p in r["paths"]:
            hit = path.startswith(p[:-1]) if p.endswith("/*") else path == p
            if hit and len(p) > best:
                best = len(p)
                service = r.get("service") or max(r["routeAction"]["weightedBackendServices"], key=lambda w: w["weight"])["backendService"]
    return service


@pytest.mark.parametrize("weight", [10, 100])
def test_receipts_wait_moves_only_its_exact_path(weight):
    live = live_shaped(canary.rule(100))
    after = live
    st = wave_plan.stages(wave_plan.wave("receipts-wait"))
    for before, to in zip(st, st[1:st.index(weight) + 1]):
        after = apply(after, wave_plan.plan(after, "receipts-wait", before, to))
    added = [r for r in after["pathMatchers"][0]["pathRules"] if r not in live["pathMatchers"][0]["pathRules"]]
    assert [r["paths"] for r in added] == [["/v2/sync-local-files/receipts/wait"]]
    assert after["pathMatchers"][0]["pathRules"][:3] == live["pathMatchers"][0]["pathRules"]
    # Everything else under /v2/sync-local-files keeps its answer, the sync rule included.
    for path in ("/v2/sync-local-files", "/v2/sync-local-files/job-1", "/v2/sync-local-files/receipts",
                 "/v2/sync-local-files/receipts/wait/x", "/v1/sync-local-files", "/v1/sync/audio/a"):
        assert served_by(after, path) == served_by(live, path)
    if weight == 100:
        assert served_by(after, "/v2/sync-local-files/receipts/wait") == canary.TARGET


def test_receipts_wait_refuses_a_sync_wildcard_over_its_path():
    # Had /v2/sync-local-files/* gone to the sync service, the wave would take its traffic: refuse.
    with pytest.raises(ValueError, match="does not fall through"):
        wave_plan.plan(live_shaped({"paths": ["/v2/sync-local-files/*"], "service": SYNC}), "receipts-wait", 0, 10)


def test_a_boosted_wave_cannot_take_weight_until_apid_carries_the_boost(monkeypatch):
    # Go serves a policy's base limit unless the chart passes RATE_LIMIT_BOOST (100 in prod):
    # 1/100 of Python's. The inverse stays open.
    monkeypatch.setattr(wave_plan, "boost_installed", lambda: False)
    live = snapshot()
    for name in ("2B", "2C", "2D"):
        with pytest.raises(ValueError, match="RATE_LIMIT_BOOST_EXEMPT and RATE_LIMIT_SHADOW_MODE"):
            wave_plan.plan(live, name, 0, 10)
    staged = snapshot(wave_plan.rule(wave_plan.wave("2B"), 10))
    assert wave_plan.current_weight(apply(staged, wave_plan.plan(staged, "2B", 10, 0)), "2B") == 0
    for name in ("2A", "receipts-wait"):  # no boosted policy
        assert wave_plan.current_weight(apply(live, wave_plan.plan(live, name, 0, 10)), name) == 10


def test_boosted_rate_limits_match_python():
    """Each wave route names its Python policy exactly when RATE_LIMIT_BOOST multiplies it
    (backend/route_policy_manifest.yaml, backend/utils/rate_limit_config.py)."""
    import importlib.util
    import os

    backend = HERE.parents[2] / "backend"
    os.environ.pop("RATE_LIMIT_BOOST_EXEMPT", None)
    spec = importlib.util.spec_from_file_location("rate_limit_config", backend / "utils" / "rate_limit_config.py")
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    manifest = {(r.get("method"), r["path"]): r.get("policy", {})
                for r in yaml.safe_load((backend / "route_policy_manifest.yaml").read_text())["routes"]}
    for w in wave_plan.CONTRACT["waves"]:
        for r in w["routes"]:
            name = manifest.get((r["method"], r["pattern"]), {}).get("rate_limit", {}).get("policy_name")
            if r.get("graduated"):  # no Python route, so no manifest entry: the policy must still be boosted
                name = r.get("boostedRateLimit")
            if r["unit"] == "mcp-hosted":
                # backend-integration runs at 1x even while backend runs at 100x.
                expected = {("GET", "/v1/mcp/chat/wait"): "mcp:read", ("POST", "/v1/mcp"): "mcp:sse"}
                assert name == expected.get((r["method"], r["pattern"]), None if r["pattern"].endswith("/sse") else "none")
                assert "boostedRateLimit" not in r
                continue
            if r["unit"] == "developer-cards":
                # The two ordered buckets live in dependencies.py, not the singles manifest.
                deps = (backend / "dependencies.py").read_text()
                assert 'policy_name="dev:conversation_reads_total"' in deps
                assert 'route_policy_name="dev:conversations_read"' in deps
                assert config.RATE_POLICIES["dev:conversations_read"] == (60, 3600)
                assert "dev:conversations_read" not in config.BOOST_EXEMPT_POLICIES
                name = "dev:conversation_reads_total"
            boosted = name if name in config.RATE_POLICIES and name not in config.BOOST_EXEMPT_POLICIES else None
            assert r.get("boostedRateLimit") == boosted, f"{w['name']} {r['method']} {r['pattern']}"
    assert wave_plan.CONTRACT["incumbentRateLimitBoost"] == 100


def test_each_wave_needs_half_its_expected_requests_between_the_floor_and_the_ceiling():
    # Half of the 10% first window (15 min, ruling: R-20261215-01) of measured 24 h traffic
    # (lead decision, SCA-9164), floor 10, ceiling 300.
    assert wave_plan.SLO["minWindowMinutes"] == 15
    sized = {w["name"]: wave_plan.slo(w)["minCanaryRequests"] for w in wave_plan.CONTRACT["waves"]}
    assert sized == {"2A": 32, "2B": 90, "2C": 10, "2D": 10, "receipts-wait": 116, "P1": 140, "P2": 10, "status-poll": 10, "user-migration": 10, "2E": 10, "D1": 248, "sync-upload": 185, "mcp-hosted": 35, "held-manifest": 10, "mcp-read-post": 46, "developer-cards": 10}
    # Sized in the rows Logging keeps: every error and a tenth of the successes.
    assert int(((125699 - 70882) + 70882 * 0.10) / 24 * (15 / 60) * 0.10 / 2) == 32  # 2A, sized
    assert int(((28552 - 25416) + 25416 * 0.10) / 24 * (15 / 60) * 0.10 / 2) == 2  # P2: the floor binds
    # P2 reaches its floor within the hour, so it needs no acceptance; 2C cannot.
    assert ((28552 - 25416) + 25416 * 0.10) / 24 * 0.10 >= 10
    assert 692 * 0.10 / 24 * 0.10 < 10  # 2C: under the floor in an hour, so it plans with an acceptance like 2D
    assert wave_plan.logged_daily(wave_plan.wave("P1")) == pytest.approx(21 + 2691464 * 0.10)
    # 429s are sampled like successes (panel F1, #28728): receipts-wait's 5 count as half a row.
    assert wave_plan.logged_daily(wave_plan.wave("receipts-wait")) == pytest.approx(325 + (2237942 + 5) * 0.10)
    assert [w["name"] for w in wave_plan.CONTRACT["waves"] if wave_plan.low_traffic(w)] == ["2C", "2D", "status-poll", "user-migration", "developer-cards"]
    # Every other gate condition is canary.json's, apart from the measured latency cap.
    own = ("minCanaryRequests", "maxP99Ms")
    assert {k: v for k, v in wave_plan.slo(wave_plan.wave("2C")).items() if k not in own} == {
        k: v for k, v in wave_plan.SLO.items() if k not in own}


def test_a_wave_below_the_request_floor_needs_a_named_acceptance(tmp_path):
    live = snapshot()
    with pytest.raises(ValueError, match="accept-low-traffic"):
        wave_plan.plan(live, "2D", 0, 10)
    with pytest.raises(ValueError, match="accept-low-traffic"):
        wave_plan.plan(live, "2D", 0, 10, "  ")
    assert wave_plan.current_weight(apply(live, wave_plan.plan(live, "2D", 0, 10, "David")), "2D") == 10
    staged = snapshot(wave_plan.rule(wave_plan.wave("2D"), 10))
    assert wave_plan.current_weight(apply(staged, wave_plan.plan(staged, "2D", 10, 0)), "2D") == 0  # inverse open
    # The CLI, without the fixtures: refused on the floor, then planned once accepted (the real
    # values-prod.yaml carries the boost since #28647), echoing who accepted for the receipt.
    (tmp_path / "map.json").write_text(json.dumps(live))
    cli = [sys.executable, HERE / "wave_plan.py", "plan", tmp_path / "map.json", "--wave", "2D",
           "--from-weight", "0", "--to-weight", "10"]
    out = subprocess.run(cli, capture_output=True, text=True)
    assert out.returncode == 2 and "accept-low-traffic" in out.stderr
    out = subprocess.run([*cli, "--accept-low-traffic", "David"], capture_output=True, text=True)
    assert out.returncode == 0 and "low traffic accepted by: David" in out.stderr
    assert wave_plan.current_weight(apply(live, json.loads(out.stdout)), "2D") == 10


MCP_PATH = "/.well-known/oauth-authorization-server"


def mcp_wave(monkeypatch, env=None):
    """A wave-3 shaped entry serving one mcp-metadata route (wave 3's own entry lands with its routes)."""
    pre = wave_plan.CONTRACT["unitPreconditions"]["mcp-metadata"]["env"]
    w = {**deepcopy(wave_plan.wave("2A")), "name": "W3",
         "env": [{"name": k, "value": v} for k, v in (pre if env is None else env).items()],
         "routes": [{"unit": "mcp-metadata", "method": "GET", "pattern": MCP_PATH}]}
    monkeypatch.setitem(wave_plan.WAVES, "W3", w)
    return w


def python_documents():
    # What production Python served at 2026-12-15T06:09Z (public documents), config-derived fields.
    root = "/.well-known/oauth-protected-resource"
    pr = lambda resource: {"resource": resource, "authorization_servers": ["https://api.omi.me"], "scopes_supported": ["x"]}
    return {root: pr("https://api.omi.me/v1/mcp/sse"), root + "/v1/mcp": pr("https://api.omi.me/v1/mcp"),
            root + "/v1/mcp/sse": pr("https://api.omi.me/v1/mcp/sse"),
            MCP_PATH: {"issuer": "https://api.omi.me", "authorization_endpoint": "https://api.omi.me/authorize",
                       "token_endpoint": "https://api.omi.me/token", "code_challenge_methods_supported": ["S256"]}}


def test_mcp_metadata_plans_only_when_pinned_and_equal_to_pythons_public_documents(monkeypatch):
    live = snapshot()
    mcp_wave(monkeypatch)
    with pytest.raises(ValueError, match="python-documents"):
        wave_plan.plan(live, "W3", 0, 10)
    wrong = python_documents()
    wrong[MCP_PATH]["issuer"] = "https://omi.example"
    with pytest.raises(ValueError, match="Python serves"):
        wave_plan.plan(live, "W3", 0, 10, python_documents=wrong)
    assert wave_plan.current_weight(apply(live, wave_plan.plan(live, "W3", 0, 10, python_documents=python_documents())), "W3") == 10
    staged = snapshot(wave_plan.rule(wave_plan.wave("W3"), 10))
    assert wave_plan.current_weight(apply(staged, wave_plan.plan(staged, "W3", 10, 0)), "W3") == 0  # inverse open
    mcp_wave(monkeypatch, env={"MCP_AUTHORIZATION_SERVER_URL": "https://api.omi.me"})  # resource left to Go's default
    with pytest.raises(ValueError, match="must pin"):
        wave_plan.plan(live, "W3", 0, 10, python_documents=python_documents())


def test_gos_default_and_pinned_resource_serve_the_same_documents():
    # Go, like Python's canonical_mcp_resource_url, drops /sse: the pin guards a config change.
    assert wave_plan.mcp_documents("https://api.omi.me", "https://api.omi.me/v1/mcp") == \
        wave_plan.mcp_documents("https://api.omi.me", "https://api.omi.me/v1/mcp/sse/")


def test_chart_requires_the_pinned_mcp_values_when_the_unit_loads(tmp_path):
    pre = wave_plan.CONTRACT["unitPreconditions"]["mcp-metadata"]["env"]
    allow = [*wave_plan.wave("2A")["allowlist"], "mcp-metadata"]
    env = [{"name": k, "value": v} for k, v in pre.items()]
    render(*PROD_INSTALL[:2], *wave_values(tmp_path, "2A", allowlist=allow, env=env), *PROD_INSTALL[2:])
    for broken in (env[:1], [env[0], {**env[1], "value": "https://api.omi.me/v1/mcp"}]):
        assert refuses(*PROD_INSTALL[:2], *wave_values(tmp_path, "2A", allowlist=allow, env=broken), *PROD_INSTALL[2:])


def test_mcp_read_post_requires_direct_origin_and_matching_search_mode(tmp_path):
    w = wave_plan.wave("mcp-read-post")
    key = "APID_MCP_FALLBACK_ORIGIN"
    env = [e for e in w["env"] if e["name"] != key]
    for broken in (env, [*env, {"name": key, "value": "https://api.omi.me"}]):
        assert any(key in err for err in wave_plan.apid_install_drift(w, installed_manifest(broken)))
        assert refuses(*PROD_INSTALL[:2], *wave_values(tmp_path, w["name"], env=broken), *PROD_INSTALL[2:])
    serving = matching_backend(w)
    assert not wave_plan.backend_drift(w, serving)[0]
    serving["backend-prod-00001"].append({"name": "OMI_PINECONE_ENABLED", "value": "true"})
    assert any("OMI_PINECONE_ENABLED" in err for err in wave_plan.backend_drift(w, serving)[0])


def test_chart_accepts_the_mcp_search_forward_kill_switch(tmp_path):
    env = [*wave_plan.wave("mcp-read-post")["env"], {"name": "OMI_GO_MCP_SEARCH_FORWARD", "value": "false"}]
    objects = render(*PROD_INSTALL[:2], *wave_values(tmp_path, "mcp-read-post", env=env), *PROD_INSTALL[2:])
    assert env[-1] in container(objects)["env"]


def test_plan_keeps_other_services_rules_untouched():
    live = snapshot()
    after = apply(live, wave_plan.plan(live, "2B", 0, 10))
    rules = after["pathMatchers"][0]["pathRules"]
    assert rules[:2] == live["pathMatchers"][0]["pathRules"][:2]


# --- SLO gate --------------------------------------------------------------------------------

def judged(level="url", samples=5, mismatches=0, canary=100, incumbent=900):
    return {"level": level, "samples": samples, "mismatches": mismatches, "canary_requests": canary,
            "incumbent_requests": incumbent, "canary_classes": ["2xx"], "incumbent_classes": ["2xx"]}


CREATED = {"apid-a": "2026-12-15T14:56:51Z", "apid-b": "2026-12-15T14:57:04Z"}


def observation(name="2A", weight=10, **changes):
    w = wave_plan.wave(name)
    obs = {
        "wave": name, "weight": weight, "revisions": [REVISION], "window_minutes": 60,
        "canary": {"requests": 1000, "status_5xx": 0, "p99_ms": 120,
                   "non_get": {"requests": 3, "status_405": 2, "status_404": 1, "options_status_200_or_400": 0}},
        "incumbent": {"requests": 9000, "status_5xx": 1, "p99_ms": 150},
        # wave_observe.py's shape: status-level parity, judged per route.
        "parity": {"level": "status", "routes": {wave_plan.route_key(r): judged() for r in w["routes"]}},
        "pods": {"pods": 2, "restarts": 0, "max_memory_bytes": 100 * 2**20, "memory_limit_bytes": 2**30,
                 "created": CREATED},
        "window": {"start": "2026-12-15T16:39:10Z", "end": "2026-12-15T17:39:10Z"},
    }
    if wave_plan.backend_env_names(w):
        obs["backend_env"] = matching_backend(w)  # wave_observe.py reads it for a wave with backend preconditions
    for key, value in changes.items():
        section, _, field = key.partition("__")
        if field:
            obs[section][field] = value
        else:
            obs[section] = value
    return obs


def decision(result):
    return {k: result[k] for k in ("decision", "to_weight", "reasons")}


def test_2a_latency_is_bound_by_the_incumbent_not_the_absolute_cap():
    # 2A's incumbent p99 is 9 to 12 s (load-balancer latency includes the client's transfer).
    # The 15 s cap only backstops; the ratio rule in the same window is the binding limit.
    assert wave_plan.slo(wave_plan.wave("2A"))["maxP99Ms"] == 15000
    same = observation(canary__p99_ms=9000, incumbent__p99_ms=9000)
    assert decision(wave_plan.gate(same, "2A", REVISION, 10))["decision"] == "ADVANCE"
    slower = observation(canary__p99_ms=11300, incumbent__p99_ms=9000)  # > 1.25 x 9000, < 15000
    assert decision(wave_plan.gate(slower, "2A", REVISION, 10)) == {"decision": "ROLLBACK", "to_weight": 0, "reasons": ["p99"]}
    over_cap = observation(canary__p99_ms=15100, incumbent__p99_ms=14000)  # within ratio, above cap
    assert decision(wave_plan.gate(over_cap, "2A", REVISION, 10))["reasons"] == ["p99"]


def test_measured_latency_caps_per_wave():
    caps = {name: wave_plan.slo(wave_plan.wave(name))["maxP99Ms"] for name in ("2A", "2B", "2C", "2D")}
    assert caps == {"2A": 15000, "2B": 20000, "2C": 10000, "2D": wave_plan.SLO["maxP99Ms"]}


def test_gate_advances_10_to_100_and_serves_at_100():
    result = wave_plan.gate(observation(), "2A", REVISION, 10)
    assert decision(result) == {"decision": "ADVANCE", "to_weight": 100, "reasons": []}
    assert set(result["routes"].values()) == {"url"} and result["accepted_unobserved"] == []
    full = observation(weight=100, incumbent={"requests": 0, "status_5xx": 0, "p99_ms": 0},
                       baseline={"requests": 9000, "status_5xx": 1, "p99_ms": 150})
    assert decision(wave_plan.gate(full, "2A", REVISION, 100)) == {"decision": "SERVING", "to_weight": 100, "reasons": []}


def test_gate_judges_routes_at_url_or_pattern_level_and_reports_which():
    obs = observation()
    obs["parity"]["routes"]["GET /v2/firmware/stable"] = judged("pattern", samples=40)
    result = wave_plan.gate(obs, "2A", REVISION, 10)
    assert result["decision"] == "ADVANCE" and result["routes"]["GET /v2/firmware/stable"] == "pattern"


def test_gate_holds_on_unobserved_routes_and_lists_the_incumbent_counts():
    obs = observation()
    obs["parity"]["routes"]["GET /v2/firmware/stable"] = judged("unobserved", samples=0, canary=0, incumbent=312)
    obs["parity"]["routes"]["GET /v2/agent/status"] = judged("unobserved", samples=0, canary=0, incumbent=0)
    assert decision(wave_plan.gate(obs, "2A", REVISION, 10)) == {"decision": "HOLD", "to_weight": 10, "reasons": [
        "unobserved:GET /v2/firmware/stable (incumbent 312)", "unobserved:GET /v2/agent/status (incumbent 0)"]}
    # Accepting one of two still holds on the other.
    assert wave_plan.gate(obs, "2A", REVISION, 10, ("GET /v2/agent/status",))["decision"] == "HOLD"
    result = wave_plan.gate(obs, "2A", REVISION, 10, ("GET /v2/agent/status", "GET /v2/firmware/stable"))
    assert decision(result) == {"decision": "ADVANCE", "to_weight": 100, "reasons": []}
    assert result["accepted_unobserved"] == ["GET /v2/firmware/stable", "GET /v2/agent/status"]


def test_accepting_every_route_of_an_all_unobserved_wave_covers_its_missing_parity_sample():
    obs = observation("receipts-wait")
    obs["parity"]["routes"] = {"POST /v2/sync-local-files/receipts/wait": judged("unobserved", samples=0, canary=0, incumbent=9)}
    assert decision(wave_plan.gate(obs, "receipts-wait", REVISION, 10))["reasons"] == [
        "parity", "unobserved:POST /v2/sync-local-files/receipts/wait (incumbent 9)"]
    result = wave_plan.gate(obs, "receipts-wait", REVISION, 10, ("POST /v2/sync-local-files/receipts/wait",))
    assert decision(result) == {"decision": "ADVANCE", "to_weight": 100, "reasons": []}
    assert result["accepted_unobserved"] == ["POST /v2/sync-local-files/receipts/wait"]


def test_accepting_unobserved_routes_never_overrides_other_holds_or_any_breach():
    obs = observation(window_minutes=14)
    obs["parity"]["routes"]["GET /v2/agent/status"] = judged("unobserved", samples=0, canary=0, incumbent=0)
    held = wave_plan.gate(obs, "2A", REVISION, 10, ("GET /v2/agent/status",))
    assert held["decision"] == "HOLD" and "window" in held["reasons"] and held["accepted_unobserved"] == []
    obs = observation(canary__status_5xx=5)
    obs["parity"]["routes"]["GET /v2/agent/status"] = judged("unobserved", samples=0, canary=0, incumbent=0)
    assert wave_plan.gate(obs, "2A", REVISION, 10, ("GET /v2/agent/status",))["decision"] == "ROLLBACK"


def test_an_early_short_window_holds_on_data_but_still_rolls_back_on_a_breach():
    # The first minutes of 2B are apid's first Firestore transactions in prod: read them early.
    early = dict(window_minutes=5, canary__requests=40)
    assert decision(wave_plan.gate(observation("2B", **early), "2B", REVISION, 10)) == {
        "decision": "HOLD", "to_weight": 10, "reasons": ["window", "requests"]}
    assert wave_plan.gate(observation("2B", canary__status_5xx=1, **early), "2B", REVISION, 10)["reasons"] == ["5xx"]
    obs = observation("2B", **early)
    obs["parity"]["routes"]["GET /v1/flags"] = judged("url", mismatches=1)
    assert decision(wave_plan.gate(obs, "2B", REVISION, 10)) == {
        "decision": "ROLLBACK", "to_weight": 0, "reasons": ["parity:GET /v1/flags"]}


def test_gate_holds_on_an_unpaired_route():
    obs = observation()
    obs["parity"]["routes"]["GET /v2/agent/status"] = judged("unpaired", samples=0)
    assert decision(wave_plan.gate(obs, "2A", REVISION, 10))["reasons"] == ["unpaired:GET /v2/agent/status"]


@pytest.mark.parametrize(("accept", "routes"), [
    (("GET /v1/flags",), None),  # not a 2A route
    ((), {}),  # a route the observation does not judge
])
def test_gate_refuses_unknown_routes(accept, routes):
    obs = observation()
    if routes is not None:
        obs["parity"]["routes"] = routes
    with pytest.raises(ValueError):
        wave_plan.gate(obs, "2A", REVISION, 10, accept)


@pytest.mark.parametrize(("changes", "reason"), [
    ({"canary__status_5xx": 2}, "5xx"),
    ({"canary__p99_ms": 400}, "p99"),
    ({"canary__non_get": {"requests": 3, "status_405": 1, "status_404": 1, "options_status_200_or_400": 0}}, "method"),
])
def test_gate_rolls_back_the_whole_wave_on_any_breach(changes, reason):
    result = wave_plan.gate(observation(**changes), "2A", REVISION, 10)
    assert result["decision"] == "ROLLBACK" and result["to_weight"] == 0 and reason in result["reasons"]


def test_a_status_mismatch_on_any_route_rolls_back():
    obs = observation()
    obs["parity"]["routes"]["GET /v2/firmware/latest"] = judged("pattern", mismatches=1)
    result = wave_plan.gate(obs, "2A", REVISION, 10, ("GET /v2/firmware/latest",))
    assert decision(result) == {"decision": "ROLLBACK", "to_weight": 0, "reasons": ["parity:GET /v2/firmware/latest"]}


def receipts(weight=10, **changes):
    return observation("receipts-wait", weight, **{"canary__p99_ms": 20900, "incumbent__p99_ms": 20800, **changes})


def test_receipts_wait_steps_10_to_100_under_its_own_latency_limit():
    assert decision(wave_plan.gate(receipts(), "receipts-wait", REVISION, 10))["to_weight"] == 100
    assert wave_plan.gate(receipts(canary__p99_ms=25100), "receipts-wait", REVISION, 10)["reasons"] == ["p99"]


@pytest.mark.parametrize("pods", [
    {"pods": 2, "restarts": 1, "max_memory_bytes": 100 * 2**20, "memory_limit_bytes": 2**30, "created": CREATED},
    {"pods": 2, "restarts": 0, "max_memory_bytes": 900 * 2**20, "memory_limit_bytes": 2**30, "created": CREATED},
])
def test_receipts_wait_rolls_back_on_a_pod_restart_or_memory_near_the_limit(pods):
    assert decision(wave_plan.gate(receipts(pods=pods), "receipts-wait", REVISION, 10)) == {
        "decision": "ROLLBACK", "to_weight": 0, "reasons": ["pods"]}
    # Other waves do not read pod health.
    assert wave_plan.gate(observation(pods=pods), "2A", REVISION, 10)["decision"] == "ADVANCE"


@pytest.mark.parametrize(("obs", "name", "weight"), [
    (observation(name="2B"), "2A", 10),
    (observation(), "2A", 1),  # a canary-only stage
    (observation(), "2A", 50),  # a receipts-wait stage, not 2A's
    (observation(), "2A", 0),
    (observation(weight=100), "2A", 10),
    (observation(revisions=["b" * 40]), "2A", 10),
])
def test_gate_refuses_unattributable_observations(obs, name, weight):
    with pytest.raises(ValueError):
        wave_plan.gate(obs, name, REVISION, weight)


def test_cli(tmp_path):
    live = snapshot(wave_plan.rule(wave_plan.wave("2A"), 10))
    (tmp_path / "map.json").write_text(json.dumps(live))
    (tmp_path / "obs.json").write_text(json.dumps(observation()))
    apid, python = dumps()
    (tmp_path / "apid.json").write_text(json.dumps(apid))
    (tmp_path / "py.json").write_text(json.dumps(python))
    cli = [sys.executable, HERE / "wave_plan.py"]
    run = lambda *a: json.loads(subprocess.check_output([*cli, *a]))
    patch = run("plan", tmp_path / "map.json", "--wave", "2A", "--from-weight", "10", "--to-weight", "100")
    assert wave_plan.current_weight(apply(live, patch), "2A") == 100
    assert run("current", tmp_path / "map.json", "--wave", "2A") == {"wave": "2A", "weight": 10}
    assert run("gate", tmp_path / "obs.json", "--wave", "2A", "--revision", REVISION, "--weight", "10")["decision"] == "ADVANCE"
    assert run("values", "--wave", "2A") == wave_plan.values("2A")
    audit = run("audit", tmp_path / "apid.json", tmp_path / "py.json")
    assert sorted(audit.pop("path_rule_unsafe")) == sorted(MCP_PATH_WARNINGS)
    assert audit == {"clean": True, "problems": []}
    python.remove({"method": "GET", "path": "/v1/static-map"})
    (tmp_path / "py.json").write_text(json.dumps(python))
    assert subprocess.run([*cli, "audit", tmp_path / "apid.json", tmp_path / "py.json"], capture_output=True).returncode == 1
    assert subprocess.run([*cli, "plan", tmp_path / "map.json", "--wave", "2A", "--from-weight", "0", "--to-weight", "100"],
                          capture_output=True).returncode == 2


# --- The apid-install and apid-rollback guard ------------------------------------------------

BASE = ["desktop", "updates"]


def staged(*moves):
    live = snapshot()
    for name, frm, to in moves:
        live = apply(live, (canary.plan(live, frm, to) if name == "policy" else wave_plan.plan(live, name, frm, to)))
    return live


def test_guard_allows_any_release_while_nothing_routes():
    assert wave_plan.guard(snapshot(), ["desktop"]) == {"routed": [], "allowlist": ["desktop"]}


def test_guard_allows_rolls_that_keep_every_routed_unit():
    live = staged(("policy", 0, 1), ("2A", 0, 10), ("2A", 10, 100), ("2B", 0, 10))
    allow = wave_plan.wave("2B")["allowlist"]
    # insights loads for 2B but none of its routes moves (knowledge-graph/canonical left 2B).
    routed = sorted(set(allow) - {"insights"})
    assert wave_plan.guard(live, allow)["routed"] == routed
    # A superset (loading 2C ahead of its routes) is also fine.
    assert wave_plan.guard(live, wave_plan.wave("2C")["allowlist"])["routed"] == routed


@pytest.mark.parametrize(("moves", "allowlist", "dropped"), [
    ([("policy", 0, 1)], ["desktop"], "updates"),  # a dark rollback while update-policy serves
    ([("2B", 0, 10)], BASE, "action-items"),  # a 10% wave counts
    ([("2C", 0, 10), ("2C", 10, 100)], wave_plan.wave("2B")["allowlist"], "chat-sessions"),
])
def test_guard_refuses_a_release_that_drops_a_routed_unit(moves, allowlist, dropped):
    with pytest.raises(ValueError, match=f"would drop routed units .*{dropped}"):
        wave_plan.guard(staged(*moves), allowlist)
    # Inverting the routes first lifts the refusal.
    live = staged(*moves)
    for name, _, to in reversed(moves):
        if to:
            live = apply(live, canary.plan(live, to, 0) if name == "policy" else wave_plan.plan(live, name, to, 0))
            break
    assert wave_plan.guard(live, allowlist)["routed"] == []


@pytest.mark.parametrize("live", [
    snapshot({"paths": ["/v1/unreviewed"], "service": canary.TARGET}),
    snapshot(default=canary.TARGET),
])
def test_guard_refuses_an_apid_rule_it_cannot_attribute(live):
    with pytest.raises(ValueError):
        wave_plan.guard(live, wave_plan.wave("2C")["allowlist"])


def test_guard_ignores_rules_with_no_apid_share():
    zero = {"paths": ["/v1/other"], "routeAction": {"weightedBackendServices": [
        {"backendService": canary.INCUMBENT, "weight": 100}, {"backendService": canary.TARGET, "weight": 0}]}}
    assert wave_plan.guard(snapshot(zero), BASE)["routed"] == []


def test_guard_cli_reads_the_rendered_manifest(tmp_path):
    live = staged(("2B", 0, 10))
    (tmp_path / "map.json").write_text(json.dumps(live))
    cli = [sys.executable, HERE / "wave_plan.py", "guard", tmp_path / "map.json"]
    for options, code in ((PROD_INSTALL, 0), ([], 2)):  # prod values load 2B; the dark default does not
        (tmp_path / "apid.yaml").write_text(subprocess.check_output(["helm", "template", "dark", HERE, *options], text=True))
        assert subprocess.run([*cli, tmp_path / "apid.yaml"], capture_output=True).returncode == code


LIST = "GET /v1/conversations"
LEVERS = '{"conversation_list_cursor": 100, "conversation_list_bookmark": 100, "conversation_list_bookmark_shadow": 0, "deletion_marker_cache": 100, "subscription_cache": 100}'
# Production backend-pd14c61a-36066 and backend-p3d793cb-37702 at ro-prod 2026-12-15T12:32-12:43Z, drift-list
# names only. BUCKET_OBJECT_LAKE is plain and empty (Cloud Run omits the empty `value`); only
# CONVERSATIONS_V3_LIVE_RECAP_COHORT is a secret reference.
PROD_BACKEND = {"BUCKET_OBJECT_LAKE": "", "DELETION_MARKER_FOUND_CACHE": "false", "FIRESTORE_READ_LEVERS": LEVERS,
                "FSR_DELETION_NEGATIVE_TTL_SECONDS": "30", "HTTP_GET_TIMEOUT": "30",
                "HOME_SETTLED_EMPTY_WIRE_ENABLED": "true", "HOME_TRANSCRIPTION_PRESENTATION_GATE": "true",
                "HOME_TRANSCRIPTION_DEADLINE_SECONDS": "7200", "HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED": "true",
                "HOME_TRANSCRIPTION_MAX_AGE_SECONDS": "86400", "HOME_PROCESSING_MAX_AGE_SECONDS": "21600",
                "ENRICHMENT_MAX_AGE_HOURS": "72", "FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED": "true",
                # backend-p3d793cb-37702 at 12:43Z; OMI_HOME_VISIBILITY_INDEX_ENABLED/OWNERS/PERCENT are unset.
                # Go defaults differ (CONVERSATIONS_V3_STAGE beta), so the promotion PR must pin these.
                "CONVERSATIONS_V3": "on", "CONVERSATIONS_V3_STAGE": "all", "OMI_HOME_VISIBILITY_INDEX_STAGE": "beta",
                "OMI_HOME_VISIBILITY_INDEX_WRITERS_SERVING_AT": "2026-12-02T05:15:00Z"}
SECRET_REFS = [{"name": "CONVERSATIONS_V3_LIVE_RECAP_COHORT",
                "valueFrom": {"secretKeyRef": {"name": "CONVERSATIONS_V3_LIVE_RECAP_COHORT", "key": "1"}}}]


def conv_wave(monkeypatch, env=None):
    """A conversation-read wave (its own entry lands with the conversations promotion PR)."""
    apid = {**PROD_BACKEND, "FIRESTORE_READ_LEVERS": '{"conversation_list_cursor":100,"conversation_list_bookmark":100,"deletion_marker_cache":100}'}
    apid.pop("BUCKET_OBJECT_LAKE"), apid.pop("DELETION_MARKER_FOUND_CACHE")
    w = {**deepcopy(wave_plan.wave("2A")), "name": "C1",
         "env": [{"name": k, "value": v} for k, v in (apid if env is None else env).items()],
         "routes": [{"unit": "conversations", "method": "GET", "pattern": "/v1/conversations"}]}
    monkeypatch.setitem(wave_plan.WAVES, "C1", w)
    return w


def backend(**changes):
    env = {**PROD_BACKEND, **changes}
    # As `gcloud run revisions describe` prints them: an empty plain value has no `value` key.
    return {"backend-prod-00001": [{"name": k, **({"value": v} if v else {})} for k, v in env.items() if v is not None]
            + SECRET_REFS}


def test_2c_keeps_only_the_routes_cleared_to_the_leaf():
    keys = {wave_plan.route_key(r) for r in wave_plan.wave("2C")["routes"]}
    # /count and /hidden-noise-counts are out until Go ports Python's reads and arithmetic;
    # reconcile 503s a page holding a message with files, memories, evidence or charts;
    # open-loops is out until Go reads OPEN_LOOPS_ENABLED (and the recap mode) per request as
    # Python does: a precondition read only at planning cannot follow a flag flipped later.
    out = {"GET /v1/conversations/count", "GET /v1/conversations/hidden-noise-counts",
           "GET /v2/desktop/messages/reconcile", "GET /v1/review/open-loops"}
    assert keys == {"GET /v1/entities", "GET /v1/review/changes", "GET /v1/users/stats/chat-messages"}
    assert not any(k.split(" ", 1)[1] in wave_plan.paths(w) for w in wave_plan.CONTRACT["waves"] for k in out)
    assert [n for n, _ in wave_plan.route_preconditions(wave_plan.wave("2C"))] == ["review-surface"]


def test_the_review_routes_equal_python_only_while_the_review_surface_is_on():
    w = wave_plan.wave("2C")
    assert wave_plan.backend_drift(w, OPEN_LOOPS_BACKEND) == ([], [])
    env = lambda *entries: {"backend-prod-00001": [{"name": n, "value": v} for n, v in entries]}
    # routers/review.py:44-49 404s every review route unless the surface is on.
    for entries, problem in (((), "REVIEW_SURFACE_MODE is None on backend, 'on'"),
                             ((("REVIEW_SURFACE_MODE", "off"),), "REVIEW_SURFACE_MODE is 'off' on backend")):
        problems, _ = wave_plan.backend_drift(w, env(*entries))
        assert len(problems) == 1 and problem in problems[0], problems
    with pytest.raises(ValueError, match="names outside the drift list"):
        wave_plan.backend_drift(w, env(("REVIEW_SURFACE_MODE", "on"), ("CALLS_RECAP_MODE", "off")))
    with pytest.raises(ValueError, match="REVIEW_SURFACE_MODE"):
        wave_plan.plan(snapshot(), "2C", 0, 10, low_traffic_accepted_by="test", backend_env=env(("REVIEW_SURFACE_MODE", "off")))


def test_conversation_reads_plan_only_when_backend_matches_what_go_assumes(monkeypatch):
    live = snapshot()
    w = conv_wave(monkeypatch)
    names = wave_plan.backend_env_names(w)
    assert {"BUCKET_OBJECT_LAKE", "FIRESTORE_READ_LEVERS", "OMI_LIST_READ_MAX_DOCUMENTS", "HOME_STEP_PROJECTION",
            "CONVERSATIONS_V3_LIVE_RECAP_COHORT", "DELETION_MARKER_FOUND_CACHE"} <= set(names)
    with pytest.raises(ValueError, match="pass --backend-env"):
        wave_plan.plan(live, "C1", 0, 10)
    assert wave_plan.current_weight(apply(live, wave_plan.plan(live, "C1", 0, 10, backend_env=backend())), "C1") == 10
    problems, notes = wave_plan.backend_drift(w, backend())
    assert problems == []
    assert "backend-prod-00001: CONVERSATIONS_V3_LIVE_RECAP_COHORT comes from a secret reference; not read" in notes
    assert any(n.startswith("by hand (conversation-reads): Redis") for n in notes)
    staged = snapshot(wave_plan.rule(w, 10))
    assert wave_plan.current_weight(apply(staged, wave_plan.plan(staged, "C1", 10, 0)), "C1") == 0  # inverse open


def test_indexed_list_reads_bind_only_the_list_wave():
    # apid writes P1's compact page as Python does under its own OMI_INDEXED_LIST_READS_ENABLED
    # (SCA-7207); the detail route never reads it, so P2 and D1 do not compare it.
    flag = "OMI_INDEXED_LIST_READS_ENABLED"
    p1 = wave_plan.wave("P1")
    assert flag in wave_plan.apid_compared_names(p1)
    assert not any(flag in wave_plan.backend_env_names(wave_plan.wave(n)) for n in ("P2", "D1"))
    on = matching_backend(p1)
    assert {"name": flag, "value": "true"} in on["backend-prod-00001"]
    assert wave_plan.backend_drift(p1, on)[0] == []
    off = {r: [e for e in entries if e["name"] != flag] for r, entries in on.items()}
    assert wave_plan.backend_drift(p1, off)[0] == [
        f"backend-prod-00001 (conversation-list-indexed-reads): {flag} is None on backend, 'true' in apid's chart values"]



def test_transcript_percent_is_safe_only_for_the_exact_capture_poll():
    p1 = wave_plan.wave("P1")
    serving = matching_backend(p1)
    serving["backend-prod-00001"].append({"name": "OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT", "value": "25"})
    assert not wave_plan.backend_drift(p1, serving)[0]
    for name in ("P1", "future-home"):
        broader = deepcopy(p1)
        broader["name"] = name
        broader["routes"][0]["queryParameterMatches"][0]["exactMatch"] = "completed"
        assert "outside the capture poll" in wave_plan.backend_drift(broader, serving)[0][0]


@pytest.mark.parametrize("name, value", [
    ("OMI_HOME_VISIBILITY_INDEX_PERCENT", "1"), ("OMI_HOME_VISIBILITY_INDEX_ENABLED", "false")])
def test_the_home_index_ramp_and_its_rollback_hold_only_the_default_home_list(name, value):
    for wave in ("P1", "P2", "D1"):
        serving = matching_backend(wave_plan.wave(wave))
        serving["backend-prod-00001"].append({"name": name, "value": value})
        problems, notes = wave_plan.backend_drift(wave_plan.wave(wave), serving)
        assert problems == [] and any(name in n and "reported" in n for n in notes)
        assert name not in wave_plan.apid_compared_names(wave_plan.wave(wave))
    broader = deepcopy(wave_plan.wave("P1"))
    del broader["routes"][0]["queryParameterMatches"]
    problems, _ = wave_plan.backend_drift(broader, serving)
    assert any(f"{name} is {value!r} on backend, None in apid" in p for p in problems)
    # A chart that carries the value is not enough: the installed release must carry it too.
    broader["env"] = [*broader["env"], {"name": name, "value": value}]
    assert not any(name in p for p in wave_plan.backend_drift(broader, serving)[0])
    stale = installed_manifest([e for e in broader["env"] if e["name"] != name])
    assert wave_plan.apid_install_drift(broader, stale) == [f"{name} is None in the installed apid, {value!r} in the wave"]


def test_transcript_certified_owners_still_hold_p1():
    name = "OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS"
    p1 = wave_plan.wave("P1")
    assert name in wave_plan.backend_env_names(p1)
    assert not any(name in wave_plan.backend_env_names(wave_plan.wave(n)) for n in ("P2", "D1"))
    on = matching_backend(p1)
    assert wave_plan.backend_drift(p1, on)[0] == []
    held = {r: [*entries, {"name": name, "value": "0"}] for r, entries in on.items()}
    assert wave_plan.backend_drift(p1, held)[0] == [
        f"backend-prod-00001 (conversation-list-indexed-reads): {name} is set; Go assumes it unset"]
    with pytest.raises(ValueError, match=f"{name} is set"):
        wave_plan.plan(snapshot(), "P1", 0, 10, backend_env=held, apid_manifest=installed_manifest(p1["env"]))

@pytest.mark.parametrize("changes, refused", [
    ({"OMI_LIST_READ_MAX_DOCUMENTS": "100"}, "OMI_LIST_READ_MAX_DOCUMENTS is set"),
    ({"OMI_INDEXED_LIST_READS_ENABLED": "true"}, "OMI_INDEXED_LIST_READS_ENABLED is 'true' on backend, None in apid"),
    ({"BUCKET_OBJECT_LAKE": "omi-lake"}, "BUCKET_OBJECT_LAKE is non-empty"),
    ({"OMI_LIST_LEAN_SKIP_ENABLED": "off"}, "OMI_LIST_LEAN_SKIP_ENABLED='off' is off"),
    ({"HOME_HIDE_BELOW_FLOOR_ROWS": "0"}, "HOME_HIDE_BELOW_FLOOR_ROWS='0' is off"),
    ({"DELETION_MARKER_FOUND_CACHE": None}, "DELETION_MARKER_FOUND_CACHE must be set to a false word"),
    ({"HOME_STEP_PROJECTION": "serve"}, "HOME_STEP_PROJECTION is 'serve' on backend, None in apid"),
    ({"HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED": None}, "HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED is None on backend, 'true'"),
    ({"FIRESTORE_READ_LEVERS": LEVERS.replace('"conversation_list_cursor": 100', '"conversation_list_cursor": 50')},
     "conversation_list_cursor=50 is a partial rollout"),
    ({"FIRESTORE_READ_LEVERS": LEVERS.replace('"conversation_list_bookmark_shadow": 0', '"conversation_list_bookmark_shadow": 100')},
     "conversation_list_bookmark_shadow is 100 on backend, 0 in apid"),
])
def test_each_drift_refuses_the_stage(monkeypatch, changes, refused):
    conv_wave(monkeypatch)
    with pytest.raises(ValueError, match=re.escape(refused)):
        wave_plan.plan(snapshot(), "C1", 0, 10, backend_env=backend(**changes))


def test_apid_without_the_levers_mints_no_cursors_and_is_refused(monkeypatch):
    env = {**PROD_BACKEND}
    env.pop("BUCKET_OBJECT_LAKE"), env.pop("DELETION_MARKER_FOUND_CACHE"), env.pop("FIRESTORE_READ_LEVERS")
    conv_wave(monkeypatch, env=env)
    with pytest.raises(ValueError, match="conversation_list_cursor is 100 on backend, 0 in apid"):
        wave_plan.plan(snapshot(), "C1", 0, 10, backend_env=backend())


def test_the_backend_read_carries_only_plain_drift_list_names(monkeypatch):
    conv_wave(monkeypatch)
    secret = backend()
    secret["backend-prod-00001"].append({"name": "OMI_LIST_READ_MAX_DOCUMENTS", "valueFrom": {"secretKeyRef": {}}})
    with pytest.raises(ValueError, match="read no secret"):
        wave_plan.plan(snapshot(), "C1", 0, 10, backend_env=secret)
    revealed = backend()
    revealed["backend-prod-00001"][-1] = {"name": "CONVERSATIONS_V3_LIVE_RECAP_COHORT", "value": "x"}
    with pytest.raises(ValueError, match="read no secret"):
        wave_plan.plan(snapshot(), "C1", 0, 10, backend_env=revealed)
    lake_ref = backend(BUCKET_OBJECT_LAKE=None)
    lake_ref["backend-prod-00001"].append({"name": "BUCKET_OBJECT_LAKE", "valueFrom": {"secretKeyRef": {}}})
    with pytest.raises(ValueError, match="read no secret"):
        wave_plan.plan(snapshot(), "C1", 0, 10, backend_env=lake_ref)
    extra = backend()
    extra["backend-prod-00001"].append({"name": "OPENAI_API_KEY", "value": "x"})
    with pytest.raises(ValueError, match="names outside the drift list"):
        wave_plan.plan(snapshot(), "C1", 0, 10, backend_env=extra)
    two = {**backend(), "backend-prod-00002": backend(OMI_LIST_READ_MAX_DOCUMENTS="5")["backend-prod-00001"]}
    with pytest.raises(ValueError, match="backend-prod-00002 .*OMI_LIST_READ_MAX_DOCUMENTS"):
        wave_plan.plan(snapshot(), "C1", 0, 10, backend_env=two)


def test_a_blocked_route_never_plans_forward(monkeypatch):
    # apid has no thumbnail signer: reconcile serves only Python-cached URLs, which age out.
    w = {**deepcopy(wave_plan.wave("2C")), "name": "R1",
         "routes": [{"unit": "chat-sessions", "method": "GET", "pattern": "/v2/desktop/messages/reconcile"}]}
    monkeypatch.setitem(wave_plan.WAVES, "R1", w)
    with pytest.raises(ValueError, match="blocked route: msg-reconcile: .*signBlob"):
        wave_plan.plan(snapshot(), "R1", 0, 10, low_traffic_accepted_by="test")
    staged = snapshot(wave_plan.rule(w, 10))
    assert wave_plan.current_weight(apply(staged, wave_plan.plan(staged, "R1", 10, 0)), "R1") == 0  # inverse open


def seen(counts=None, targets=2, series=4, revision=REVISION, sampled=None, pods=2):
    """wave_observe.py's `refusals`: kubectl pods, Managed Prometheus coverage, exported series and counts."""
    return {"counter": "omi_apid_conversation_read_refused_total", "pods": {REVISION: pods},
            "scraped_targets": {revision: targets},
            "series": {revision: series}, "sampled": {revision: series if sampled is None else sampled},
            "counts": {revision: counts or {}}}


def test_any_counted_refusal_stops_the_conversation_ramp(monkeypatch):
    conv_wave(monkeypatch)
    obs = observation("C1")
    with pytest.raises(ValueError, match="must carry `refusals`"):
        wave_plan.gate(obs, "C1", REVISION, 10)
    # An operator map without scrape evidence is not an observation (panel F1: `{}` advanced).
    for bare in ({}, {f"{LIST} x": 0}, {**seen(), "counter": "other_total"}, {k: v for k, v in seen().items() if k != "series"}):
        with pytest.raises(ValueError, match="must carry `refusals`"):
            wave_plan.gate({**obs, "refusals": bare}, "C1", REVISION, 10)
    assert decision(wave_plan.gate({**obs, "refusals": seen()}, "C1", REVISION, 10))["decision"] == "ADVANCE"
    held = wave_plan.gate({**obs, "refusals": seen({f"{LIST} locked_structured_list": 1, f"{LIST} other": 0})}, "C1", REVISION, 10)
    assert decision(held) == {"decision": "HOLD", "to_weight": 10,
                              "reasons": [f"refused:{LIST} locked_structured_list (omi_apid_conversation_read_refused_total 1)"]}
    quiet = observation("C1", parity={"level": "status", "routes": {LIST: judged(level="unobserved", samples=0, canary=0)}},
                        refusals=seen({f"{LIST} x": 2}))
    accepted = wave_plan.gate(quiet, "C1", REVISION, 10, accept_unobserved=(LIST,))
    assert accepted["decision"] == "HOLD" and any(r.startswith("refused:") for r in accepted["reasons"])


def test_unscraped_or_unexported_refusals_hold_and_no_flag_accepts_them(monkeypatch):
    conv_wave(monkeypatch)
    for refusals, reason in ((seen(targets=0), "refusals-unscraped:conversation-reads"),
                             # Panel F3 (#28725): one of two pods has no `up` series at all.
                             (seen(targets=1), "refusals-unscraped:conversation-reads"),
                             (seen(targets=2, pods=3), "refusals-unscraped:conversation-reads"),
                             (seen(revision="b" * 40), "refusals-unscraped:conversation-reads"),
                             (seen(series=0), "refusals-unexported:conversation-reads"),
                             (seen(sampled=3), "refusals-unsampled:conversation-reads")):
        result = wave_plan.gate(observation("C1", refusals=refusals), "C1", REVISION, 10, accept_unobserved=(LIST,))
        assert result["decision"] == "HOLD" and [r.split(" ")[0] for r in result["reasons"]] == [reason]


def test_backend_env_names_cli():
    out = subprocess.run([sys.executable, HERE / "wave_plan.py", "backend-env-names", "--wave", "2C"],
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == ["REVIEW_SURFACE_MODE"]
    out = subprocess.run([sys.executable, HERE / "wave_plan.py", "backend-env-names", "--wave", "2A"],
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == []


def test_go_defaults_do_not_stand_in_for_the_backends_conversation_stage(monkeypatch):
    # Unset in apid, Go reads CONVERSATIONS_V3_STAGE as beta; the backend serves all.
    w = conv_wave(monkeypatch)
    w["env"] = [e for e in w["env"] if e["name"] != "CONVERSATIONS_V3_STAGE"]
    problems, _ = wave_plan.backend_drift(w, backend())
    assert problems == ["backend-prod-00001 (conversation-reads): CONVERSATIONS_V3_STAGE is 'all' on backend, None in apid's chart values"]


def test_planning_a_compared_wave_reads_the_installed_apid():
    """Panel F2 (#28725): the drift check compares backend with the wave's chart env; a plan
    also proves the installed release carries it, so a wave cannot pass against values apid
    does not run."""
    w = wave_plan.wave("P1")
    assert "CONVERSATIONS_V3_STAGE" in wave_plan.apid_compared_names(w)
    assert REAL_INSTALL(w, installed_manifest(w["env"])) == []
    stale = [e if e["name"] != "CONVERSATIONS_V3_STAGE" else {**e, "value": "beta"} for e in w["env"]]
    assert REAL_INSTALL(w, installed_manifest(stale)) == ["CONVERSATIONS_V3_STAGE is 'beta' in the installed apid, 'all' in the wave"]
    with pytest.raises(ValueError, match="pass --apid-manifest"):
        REAL_INSTALL(w, None)
    assert REAL_INSTALL(wave_plan.wave("2A"), None) == []  # nothing compared, nothing to read


# Option A (SCA-9167): a backend roll can break a routed wave between stage decisions, because
# Python reads its drift-list variables per request. The gate and a standalone check catch it.

def review_off():
    return {"backend-prod-00002": [{"name": "REVIEW_SURFACE_MODE", "value": "off"}]}


def test_the_gate_rolls_back_when_the_serving_backend_drifts():
    clean = wave_plan.gate(observation("2C"), "2C", REVISION, 10, ("GET /v1/entities",))
    assert clean["decision"] != "ROLLBACK"
    result = wave_plan.gate(observation("2C", backend_env=review_off()), "2C", REVISION, 10)
    assert result["decision"] == "ROLLBACK"
    assert any(r.startswith("drift:backend-prod-00002 (review-surface): REVIEW_SURFACE_MODE is 'off'")
               for r in result["reasons"]), result["reasons"]


def test_a_secret_reference_flip_rolls_back_instead_of_aborting():
    """Panel F3 (#28730): REVIEW_SURFACE_MODE moved to a secret reference is drift the gate
    rolls back on, and `drift` names; it is not an unreadable observation."""
    flipped = {"backend-prod-00002": [{"name": "REVIEW_SURFACE_MODE", "valueFrom": {"secretKeyRef": {}}}]}
    result = wave_plan.gate(observation("2C", backend_env=flipped), "2C", REVISION, 10)
    assert result["decision"] == "ROLLBACK"
    assert "drift:backend-prod-00002: REVIEW_SURFACE_MODE is a secret reference where Go reads a plain value; " \
           "read no secret" in result["reasons"]
    routed = snapshot(wave_plan.rule(wave_plan.wave("2C"), 10))
    assert list(wave_plan.routed_drift(routed, flipped)) == ["2C"]


def test_the_gate_refuses_an_observation_without_the_backend_read():
    obs = observation("2C")
    del obs["backend_env"]
    with pytest.raises(ValueError, match="must carry `backend_env`"):
        wave_plan.gate(obs, "2C", REVISION, 10)
    assert "backend_env" not in observation("2A")  # a wave without backend preconditions reads none
    assert wave_plan.gate(observation("2A"), "2A", REVISION, 10)["decision"] == "ADVANCE"


def test_drift_checks_every_routed_wave_and_names_the_wave_and_variable(tmp_path):
    routed = snapshot(wave_plan.rule(wave_plan.wave("2C"), 10))
    env = {**matching_backend(wave_plan.wave("2C"))}
    assert wave_plan.routed_drift(routed, env) == {}
    drift = wave_plan.routed_drift(routed, review_off())
    assert list(drift) == ["2C"] and "REVIEW_SURFACE_MODE is 'off' on backend, 'on'" in drift["2C"][0]
    # A wave at weight 0 is not checked, and names outside a wave's drift list are cut, not refused.
    assert wave_plan.routed_drift(snapshot(), review_off()) == {}
    noisy = {"backend-prod-00002": [*review_off()["backend-prod-00002"], {"name": "OMI_LIST_READ_MAX_DOCUMENTS", "value": "5"}]}
    assert list(wave_plan.routed_drift(routed, noisy)) == ["2C"]
    # The CLI exits non-zero with the wave and variable named.
    (tmp_path / "MAP.json").write_text(json.dumps(routed))
    (tmp_path / "ENV.json").write_text(json.dumps(review_off()))
    out = subprocess.run([sys.executable, HERE / "wave_plan.py", "drift", tmp_path / "MAP.json",
                          "--backend-env", tmp_path / "ENV.json"], capture_output=True, text=True)
    assert out.returncode == 1 and json.loads(out.stdout)["drift"]["2C"] and not json.loads(out.stdout)["clean"]
    (tmp_path / "ENV.json").write_text(json.dumps(env))
    out = subprocess.run([sys.executable, HERE / "wave_plan.py", "drift", tmp_path / "MAP.json",
                          "--backend-env", tmp_path / "ENV.json"], capture_output=True, text=True)
    assert out.returncode == 0 and json.loads(out.stdout) == {"clean": True, "drift": {}}


def test_developer_cards_matches_off_backend_and_refuses_policy_drift():
    wave = wave_plan.wave("developer-cards")
    env = {"ACCOUNT_CUTOVER_ENFORCEMENT": "off", "DIRECTORY_ROUTING_MODE": "off",
           "HOME_TRANSCRIPTION_PRESENTATION_GATE": "true"}

    def problems(values):
        return wave_plan.backend_drift(wave, {"backend-prod": [
            {"name": key, "value": value} for key, value in values.items()]})[0]

    assert not problems(env)
    for key, value in (("ACCOUNT_CUTOVER_ENFORCEMENT", "on"), ("DIRECTORY_ROUTING_MODE", "new_owners"),
                       ("DIRECTORY_ROUTING_MODE", "false"), ("HOME_HIDE_BELOW_FLOOR_ROWS", "off"),
                       ("LADDER_V1_MCP_DAILY_CAPS_ENABLED", "true")):
        assert any(key in reason for reason in problems({**env, key: value}))


def test_backend_env_names_without_a_wave_is_every_waves_drift_list():
    out = subprocess.run([sys.executable, HERE / "wave_plan.py", "backend-env-names"], capture_output=True, text=True)
    names = json.loads(out.stdout)
    assert out.returncode == 0 and "REVIEW_SURFACE_MODE" in names
    assert set(wave_plan.backend_env_names(wave_plan.wave("P1"))) <= set(names)


def test_a_pod_replaced_inside_the_window_holds_as_its_own_reason():
    """2A rollback (SCA-9167): a node scale-down swapped an apid pod on the same revision with no
    restart; the gate now names it."""
    swapped = {"apid-a": "2026-12-15T14:56:51Z", "apid-c": "2026-12-15T17:27:59Z"}
    result = wave_plan.gate(observation("2A", pods__created=swapped), "2A", REVISION, 10)
    assert result["decision"] == "HOLD"
    assert "pods-replaced:apid-c (created after 2026-12-15T16:39:10Z)" in result["reasons"]
    # Panel F1 (#28738): the creation times must cover every observed pod.
    for missing in ({"pods__created": None}, {"window": {}}, {"pods__created": {}},
                    {"pods__created": {"apid-a": "2026-12-15T14:56:51Z"}}):
        with pytest.raises(ValueError, match="window.start` and `pods.created"):
            wave_plan.gate(observation("2A", **missing), "2A", REVISION, 10)


@pytest.mark.parametrize("minutes,requests,expected", [(14, 10, "HOLD"), (15, 9, "HOLD"), (15, 10, "ADVANCE")])
def test_status_poll_sample_gate(minutes, requests, expected):
    w = wave_plan.wave("status-poll")
    assert wave_plan.stages(w) == (0, 10, 100)
    assert w["allowlist"] == [*wave_plan.wave("P2")["allowlist"], "synchttp-status-poll"]
    obs = observation("status-poll", window_minutes=minutes, canary__requests=requests)
    assert wave_plan.gate(obs, "status-poll", REVISION, 10)["decision"] == expected


def test_plain_detail_requires_paid_lock_and_enrichment_evidence():
    assert wave_plan.slo(wave_plan.wave("D1"))["maxP99Ms"] == wave_plan.slo(wave_plan.wave("P2"))["maxP99Ms"] == 10000
    clean = {"detail paid_lock_heal": 0, "detail enrichment_owed": 0}
    obs = observation("D1", window_minutes=15, canary__p99_ms=9100, incumbent__p99_ms=9000,
                      refusals=seen(clean))
    assert wave_plan.gate(obs, "D1", REVISION, 10)["decision"] == "ADVANCE"
    for key in clean:
        for counts in ({k: v for k, v in clean.items() if k != key}, {**clean, key: 1}):
            result = wave_plan.gate({**obs, "refusals": seen(counts)}, "D1", REVISION, 10)
            assert result["decision"] == "HOLD" and key in result["reasons"][0]
    obs["canary"]["p99_ms"] = 10001
    assert wave_plan.gate(obs, "D1", REVISION, 10)["reasons"] == ["p99"]


def test_sync_upload_requires_pinned_env_and_exact_writes(tmp_path):
    w = wave_plan.wave("sync-upload")
    for key, name in (("env", "GO_BATCH_SESSION_BUCKET"), ("secretEnv", "GO_BATCH_SESSION_UID_ALLOWLIST")):
        changes = {key: [e for e in w[key] if e["name"] != name]}
        assert refuses(*PROD_INSTALL[:2], *wave_values(tmp_path, w["name"], **changes), *PROD_INSTALL[2:])
    apid, python = dumps()
    next(r for r in apid if r["unit"] == "synchttp-upload")["writable"] = False
    assert any("exactly" in p for p in wave_plan.audit(apid, python)[0])


# --- Graduated routes: the Python handler is deleted -----------------------------------------

@pytest.mark.parametrize("name", ["2A", "2B", "2C", "receipts-wait", "2E"])
def test_a_wave_with_a_graduated_route_never_goes_below_100(name):
    w = wave_plan.wave(name)
    assert wave_plan.graduated(w)
    for frm, to in ((100, 0), (10, 0), (0, 10), (0, 0)):
        live = snapshot(wave_plan.rule(w, frm)) if frm else snapshot()
        with pytest.raises(ValueError, match="cannot go below 100%"):
            wave_plan.plan(live, name, frm, to)
    if name in PATH_NAMES:  # forward to 100 stays open
        staged_wave = snapshot(wave_plan.rule(w, 10))
        done = apply(staged_wave, wave_plan.plan(staged_wave, name, 10, 100))
        assert wave_plan.current_weight(done, name) == 100


def test_a_wave_without_graduated_routes_keeps_its_inverse():
    w = wave_plan.wave("2D")
    assert not wave_plan.graduated(w)
    live = snapshot(wave_plan.rule(w, 100))
    assert wave_plan.current_weight(apply(live, wave_plan.plan(live, "2D", 100, 0)), "2D") == 0


CHECK_MARKS = wave_plan.check_deletion_marks  # The fixture above switches it off for the other tests.


def test_what_the_pod_says_about_deleted_lines_is_what_the_readers_do():
    manifest = subprocess.check_output(["helm", "template", "dark", HERE, *PROD_INSTALL], text=True)
    def check(manifest, *keys, **more):
        CHECK_MARKS(manifest, [{**dict(zip(("method", "pattern"), key.split())), **more} for key in keys])
    check(manifest, "GET /v1/conversations/{conversation_id}", "GET /v1/review/changes", "GET /v1/goals",
          "GET /v1/conversations/{conversation_id}/transcripts", "GET /v1/attention-items")
    for unread in ("POST /v1/mcp", "POST /v1/mcp/sse", "GET /v1/dev/user/conversations", "GET /v1/conversations"):
        with pytest.raises(ValueError, match="port the reader"):
            check(manifest, unread)
    check(None, "GET /v1/goals")
    # The list is only free of words while the route itself asks for recordings in progress.
    captures = {"name": "statuses", "exactMatch": "in_progress"}
    check(None, "GET /v1/conversations", queryParameterMatches=[captures, {"name": "limit", "exactMatch": "1"}])
    for other in ([], [{"name": "limit", "exactMatch": "1"}], [{**captures, "exactMatch": "completed"}],
                  [{"name": "statuses", "presentMatch": True}]):
        with pytest.raises(ValueError, match="pass --apid-manifest"):
            check(None, "GET /v1/conversations", queryParameterMatches=other)
    with pytest.raises(ValueError, match="does not leave deleted lines out of"):
        CHECK_MARKS(manifest + "\n---\n" + manifest, [{"method": "GET", "pattern": "/v1/review/changes"}])
    go, python = HERE.parents[1] / "internal/adapters", HERE.parents[2] / "backend/database/conversation_disclosure.py"
    assert 'Unmarked = "v3_beside_unmarked"' in (go.parent / "playback/snapshot.go").read_text()
    for reader, call in {
            "conversationviews/readmodel/disclosure/disclosure.go": "playback.Unmarked", "reviewstore/beside_deletion.go": "playback.Unmarked",
            "conversationviews/detail.go": "playback.NamesDeletedLines(", "workstreamstore/attention.go": "playback.NamesDeletedLines("}.items():
        assert call in (go / reader).read_text()
    assert "UNMARKED = 'v3_beside_unmarked'" in python.read_text()


# Every other route that a wave can send to Go. None answers with the words of a stored conversation: a capture poll has
# recordings only (CAPTURES_ONLY), and a task, a goal, a memory, a recap or a chat is a record of its own.
WITHOUT_WORDS = """
    GET /v1/action-items/shared/{token},
    GET /v1/users/stats/chat-messages, GET /v2/chat-sessions, GET /v2/chat-sessions/{session_id},
    GET /.well-known/apple-developer-domain-association.txt, GET /v2/agent/status, POST /v2/agent/provision,
    POST /v2/agent/vm/stop-self,
    GET /v1/health, HEAD /v1/health, GET /v1/static-map, GET /v1/jit/knowledge-ledger/prompt-snapshot,
    GET /v1/jit/knowledge-ledger/mirror-snapshot, GET /v1/jit/rollout-decision, GET /v1/jit/trigger-snapshot,
    GET /v1/proactivity/feed, GET /v1/flags, GET /v1/trends, GET /v1/frame-requests/temporary/{request_id}/image,
    POST /v1/jit/trigger-feedback, POST /v1/jit/proactivity/reservations,
    POST /v1/proactivity/items/{item_id}/outcomes,
    GET /v1/users/me/paywall, GET /v1/users/me/trial, GET /v1/users/me/llm-usage/top-features,
    GET /v1/users/me/llm-usage/total, GET /v1/users/me/usage, GET /v1/users/me/llm-usage,
    GET /v1/folders/{folder_id},
    GET /v1/goals/all, GET /v1/goals/canonical/list, GET /v1/daily-score, GET /v1/scores, GET /v1/goals,
    GET /v1/goals/{goal_id}, GET /v1/goals/{goal_id}/detail, GET /v1/goals/{goal_id}/history,
    GET /v1/goals/{goal_id}/progress-events,
    GET /v1/advice, GET /v1/wrapped/{year},
    GET /v1/mcp/chat/wait, GET /v1/mcp, HEAD /v1/mcp, DELETE /v1/mcp, GET /v1/mcp/sse, HEAD /v1/mcp/sse,
    DELETE /v1/mcp/sse,
    GET /v3/memories/review-queue/{review_id},
    GET /v1/entities,
    GET /v1/candidates/control, POST /v1/staged-tasks/migrate, POST /v1/staged-tasks/migrate-conversation-items,
    POST /v1/action-items/restore-legacy-conversation-items, POST /v1/candidates/migrate-staged,
    GET /v1/candidates, GET /v1/candidates/{candidate_id}, GET /v1/staged-tasks,
    GET /v2/sync-local-files/held-audio,
    POST /v2/sync-local-files/receipts/wait,
    GET /v2/sync-local-files/{job_id},
    POST /v2/sync-local-files,
    GET /v1/announcements/changelogs, GET /v1/announcements/features, GET /v1/announcements/general,
    GET /v1/announcements/all, GET /v1/announcements/{announcement_id},
    GET /v2/firmware/latest, GET /v2/firmware/stable, GET /v2/firmware/version, GET /v2/desktop/appcast.xml,
    GET /v2/desktop/download/latest, GET /v2/desktop/download/beta, GET /v2/desktop/download/windows,
    GET /v2/desktop/update-feed/windows, GET /v2/desktop/releases/{release_id}, GET /v2/desktop/previews/{slug},
    GET /v2/desktop/previews/{slug}/{source_sha},
    GET /v1/daily-summaries/{summary_id}/shared,
    POST /v1/users/migration/batch-requests,
    GET /v1/users/profile, GET /v1/users/available-languages, GET /v1/users/assistant-settings,
    GET /v1/users/language, GET /v1/users/location-context-consent, GET /v1/users/private-cloud-sync,
    GET /v1/users/store-recording-permission, GET /v1/users/training-data-opt-in,
    GET /v1/users/transcription-preferences,
"""


def test_every_route_that_go_can_answer_is_one_or_the_other():
    """A new route, in whichever unit, has to be called one that answers with a conversation or one that does not."""
    known = {line.strip() for line in WITHOUT_WORDS.replace("\n", " ").split(",")} - {""}
    found = {wave_plan.route_key(r) for n in NAMES for r in wave_plan.wave(n)["routes"]}
    assert not known & wave_plan.CARD_ROUTES
    assert known <= found <= known | wave_plan.CARD_ROUTES
