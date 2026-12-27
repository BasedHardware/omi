"""Run with pytest from backend-go.

api.omi.me on method-aware route rules (ruling 2026-12-14T23:12Z): conversion, the offline
dry diff, and canary.py / wave_plan.py in both matcher modes.
"""

from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import canary  # noqa: E402
import urlmap  # noqa: E402
import wave_plan  # noqa: E402


REAL_GRADUATED = wave_plan.graduated


@pytest.fixture(autouse=True)
def nothing_graduated(monkeypatch):
    """Walks below cover the two matcher modes' stage mechanics (test_wave_plan.py and
    test_canary.py hold the graduated refusals)."""
    monkeypatch.setattr(wave_plan, "graduated", lambda w: [])
    monkeypatch.setitem(canary.CONTRACT, "graduated", False)

ROOT = canary.ROOT
SYNC, LISTEN, INTEGRATION = ROOT + "custom-domains-api-omi-me-backend-sync-49a4-be", ROOT + "backend-listen-be", ROOT + "prod-omi-backend-integration"
NAMES = list(wave_plan.WAVES)



# Production backend-p7011d70-43692 and backend-p7233630-41874 at ro-prod 2026-12-15T14:12Z:
# REVIEW_SURFACE_MODE=on. Walks and stage tests plan 2C (review-surface precondition) against it.
CONTRACT_WAVES = {w["name"]: w for w in deepcopy(wave_plan.CONTRACT["waves"])}


@lru_cache
def upload_manifest(name="sync-upload"):
    return subprocess.check_output(
        ["helm", "template", "dark", HERE, "-f", HERE / "values-prod.yaml", "-f", "-",
         "--set-string", "image.digest=sha256:" + "a" * 64],
        input=json.dumps({"canary": wave_plan.values(name)}), text=True)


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
    # Walks plan routes whose readers are still to come; the check has its own test below.
    monkeypatch.setattr(wave_plan, "check_deletion_marks", lambda *_: None)


@pytest.fixture(autouse=True)
def walk_every_wave(monkeypatch):
    # These tests walk every wave's stages on the map; the low-traffic floor (2D) is a planning
    # acceptance, tested in test_wave_plan.py, not a property of the route rules.
    monkeypatch.setattr(wave_plan, "low_traffic", lambda w: False)


def live(*apid_rules):
    """The shape of the live api.omi.me matcher on 2026-12-14 (fingerprint IMW9xmyB20M=)."""
    return {
        "kind": "compute#urlMap", "id": "1", "selfLink": "x", "creationTimestamp": "t",
        "name": "custom-domains-49a4", "fingerprint": "fp", "defaultUrlRedirect": {"httpsRedirect": True},
        "hostRules": [{"hosts": ["apps.omi.me"], "pathMatcher": "apps"}, {"hosts": ["api.omi.me"], "pathMatcher": "api-omi-me"}],
        "pathMatchers": [
            {"name": "apps", "defaultService": ROOT + "apps-be", "pathRules": [{"paths": ["/*"], "service": ROOT + "apps-be"}]},
            {"name": "api-omi-me", "defaultService": canary.INCUMBENT, "pathRules": [
                {"paths": ["/*"], "service": canary.INCUMBENT},
                {"paths": ["/v1/sync-local-files", "/v1/users/migration/batch-requests", "/v1/sync/audio/*",
                           "/v2/sync-local-files"], "service": SYNC},
                {"paths": ["/v3/listen", "/v4/listen", "/v4/web/listen", "/v4/live-words"], "service": LISTEN},
                {"paths": ["/v2/integrations/*", "/v1/mcp/*", "/v1/mcp"], "service": INTEGRATION},
                *apid_rules,
            ]},
        ],
    }


def api(snapshot):
    return canary._matcher(snapshot)


def apply(snap, patch):
    """urlMaps.patch (JSON merge patch): each top-level key in the body replaces the map's."""
    assert patch["fingerprint"] == snap["fingerprint"]
    return {**snap, **patch}


SAMPLES = ["/", "/v1/sync-local-files", "/v1/sync/audio/x", "/v1/sync/audio", "/v2/sync-local-files/abc",
           "/v4/listen", "/v1/mcp", "/v1/mcp/x", "/v2/integrations/a/b", canary.PATH, "/v2/firmware/latest"]


# --- Resolution ------------------------------------------------------------------------------

def test_path_rules_take_exact_then_longest_prefix_then_default():
    m = api(live())
    assert urlmap.resolve(m, "GET", "/v1/mcp") == {"service": INTEGRATION}
    assert urlmap.resolve(m, "POST", "/v1/sync/audio/x") == {"service": SYNC}
    assert urlmap.resolve(m, "GET", "/v1/sync/audio") == {"service": canary.INCUMBENT}  # `/x/*` never matches `/x`
    assert urlmap.resolve(m, "GET", "/anything") == {"service": canary.INCUMBENT}


def test_route_rules_take_the_first_match_by_priority_and_method():
    m = {"defaultService": "d", "routeRules": [
        {"priority": 5, "matchRules": [{"prefixMatch": "/a/"}], "service": "prefix"},
        {"priority": 1, "matchRules": [{"fullPathMatch": "/a/b", "headerMatches": [{"headerName": ":method", "exactMatch": "GET"}]}],
         "service": "get"},
        {"priority": 2, "matchRules": [{"pathTemplateMatch": "/t/{id=*}/x"}], "service": "tpl"},
    ]}
    assert urlmap.resolve(m, "GET", "/a/b") == {"service": "get"}
    assert urlmap.resolve(m, "POST", "/a/b") == {"service": "prefix"}
    assert urlmap.resolve(m, "GET", "/t/1/x") == {"service": "tpl"}
    assert urlmap.resolve(m, "GET", "/t/1/2/x") == {"service": "d"}


@pytest.mark.parametrize("path", ["/v1/mcp?x=1", "/v1/mcp#frag", "/v1/sync/audio/x?y=/z", "/v1/sync/audio?/x"])
def test_both_modes_match_the_path_without_its_query_string(path):
    for m in (api(live()), api(converted(live()))):
        bare = path.split("?")[0].split("#")[0]
        for method in urlmap.METHODS:
            assert urlmap.resolve(m, method, path) == urlmap.resolve(m, method, bare)
    assert urlmap.resolve(api(live()), "GET", "/v1/sync/audio?/x") == {"service": canary.INCUMBENT}


def test_route_rules_ignore_the_query_string_for_every_predicate():
    m = {"defaultService": "d", "routeRules": [
        {"priority": 1, "matchRules": [{"fullPathMatch": "/a"}], "service": "full"},
        {"priority": 2, "matchRules": [{"prefixMatch": "/p/"}], "service": "prefix"},
        {"priority": 3, "matchRules": [{"pathTemplateMatch": "/t/{id=*}"}], "service": "tpl"},
    ]}
    assert urlmap.resolve(m, "GET", "/a?b=c") == {"service": "full"}
    assert urlmap.resolve(m, "GET", "/p?/x") == {"service": "d"}  # `?/x` is query, not path
    assert urlmap.resolve(m, "GET", "/t/1?x=/2") == {"service": "tpl"}


@pytest.mark.parametrize("match", [
    {"regexMatch": "/a.*"},
    {"prefixMatch": "/a/", "headerMatches": [{"headerName": "x-env", "prefixMatch": "be"}]},
    {"prefixMatch": "/a/", "headerMatches": [{"headerName": "x-env", "exactMatch": "beta", "invertMatch": True}]},
    {"prefixMatch": "/a/", "headerMatches": [{"headerName": ":authority", "exactMatch": "api.omi.me"}]},
    {"prefixMatch": "/a/", "headerMatches": [{"headerName": ":method", "regexMatch": "GET|HEAD"}]},
    {"prefixMatch": "/a/", "queryParameterMatches": [{"name": "q", "presentMatch": False}]},
    {"prefixMatch": "/a/", "queryParameterMatches": [{"name": "q", "exactMatch": "1", "regexMatch": "1"}]},
    {"prefixMatch": "/a/", "queryParameterMatches": [{"name": "q"}]},
    {"prefixMatch": "/a/", "queryParameterMatches": [{"name": "q", "regexMatch": "(?=1)1"}]},  # not RE2
    {"prefixMatch": "/a/", "ignoreCase": True},
])
def test_resolver_refuses_predicates_it_does_not_model(match):
    with pytest.raises(ValueError):
        urlmap.resolve({"defaultService": "d", "routeRules": [{"priority": 1, "matchRules": [match], "service": "s"}]}, "GET", "/a/b")


def test_a_matcher_with_both_modes_is_refused():
    m = live()
    api(m)["routeRules"] = [{"priority": 1, "matchRules": [{"prefixMatch": "/"}], "service": "s"}]
    with pytest.raises(ValueError):
        api(m)


# --- Conversion and dry diff -----------------------------------------------------------------

def converted(snapshot):
    return wave_plan.convert(snapshot)


@pytest.mark.parametrize("apid_rules", [
    [],
    [canary.rule(100)],
    [canary.rule(1)],  # carried at its live weight
    [canary.rule(100), wave_plan.rule(wave_plan.wave("2A"), 100), wave_plan.rule(wave_plan.wave("2B"), 10)],
])
def test_convert_is_equivalent_for_every_method_and_path(apid_rules):
    before = live(*apid_rules)
    after = converted(before)
    result = wave_plan.dry_diff(before, after)
    assert result["equivalent"], result
    assert result["before"]["rules"] == 4 + len(apid_rules)
    m = api(after)
    assert "pathRules" not in m and urlmap.mode(m) == "route"
    # The redundant `/*` is gone; each other path is its own rule; apid rules keep their slots.
    assert len(m["routeRules"]) == 11 + len(apid_rules)
    assert [r["priority"] for r in m["routeRules"]] == sorted(r["priority"] for r in m["routeRules"])
    # Nothing else changes, output-only fields are dropped, the fingerprint still fences the import.
    assert after["pathMatchers"][0] == before["pathMatchers"][0] and after["fingerprint"] == "fp"
    assert not {"kind", "id", "selfLink", "creationTimestamp"} & set(after)


def test_convert_orders_exact_paths_then_longest_prefixes():
    m = api(converted(live()))
    preds = [urlmap.path_predicate(r["matchRules"][0]) for r in m["routeRules"]]
    kinds = [k for k, _ in preds]
    assert kinds == sorted(kinds, key=lambda k: k != "fullPathMatch")
    prefixes = [v for k, v in preds if k == "prefixMatch"]
    assert [len(p) for p in prefixes] == sorted((len(p) for p in prefixes), reverse=True)


def test_convert_carries_apid_rules_at_their_route_rule_slots():
    m = api(converted(live(canary.rule(100), wave_plan.rule(wave_plan.wave("2B"), 10))))
    rules = {r.get("description"): r for r in m["routeRules"]}
    policy, b = rules[canary.DESCRIPTION], rules["apid wave 2B"]
    assert policy["priority"] == canary.PRIORITY and policy["service"] == canary.TARGET
    assert policy["matchRules"] == [{"fullPathMatch": canary.PATH}]  # method-agnostic, as the path rule was
    assert b["priority"] == wave_plan.priority("2B") and b["routeAction"] == wave_plan.rule(wave_plan.wave("2B"), 10)["routeAction"]
    assert canary.current_weight(converted(live(canary.rule(100)))) == 100


def test_convert_emits_tests_for_every_plain_rule_and_the_default():
    after = converted(live(canary.rule(100), wave_plan.rule(wave_plan.wave("2A"), 10)))
    t = after["tests"]
    paths = {x["path"] for x in t}
    assert {"/url-map-sample-default", "/v1/mcp", "/v1/mcp/url-map-sample", "/v1/sync/audio/url-map-sample", canary.PATH} <= paths
    assert "/v2/firmware/latest" not in paths  # weighted: no single expected service
    assert all(x["host"] == "api.omi.me" for x in t) and len(t) <= 100
    m = api(after)
    assert all(urlmap.resolve(m, "GET", x["path"]) == {"service": x["service"]} for x in t)


def test_convert_keeps_other_hosts_tests_and_refuses_over_the_cap():
    before = live()
    before["tests"] = [{"host": "apps.omi.me", "path": "/", "service": ROOT + "apps-be"}]
    after = converted(before)
    assert after["tests"][0] == before["tests"][0]
    before["tests"] *= 95
    with pytest.raises(ValueError, match="cap"):
        converted(before)


@pytest.mark.parametrize("mutate", [
    lambda m: m["routeRules"].append({"priority": 1, "matchRules": [{"prefixMatch": "/v4/"}], "service": SYNC}),
    # A wider prefix than the path rule had.
    lambda m: next(r for r in m["routeRules"] if r["matchRules"] == [{"prefixMatch": "/v1/sync/audio/"}])["matchRules"][0].update(
        prefixMatch="/v1/sync/"),
    lambda m: m.update(defaultService=SYNC),
    lambda m: m["routeRules"].pop(),
])
def test_dry_diff_fails_when_any_request_changes_backend(mutate):
    before = live(canary.rule(100))
    after = converted(before)
    mutate(api(after))
    result = wave_plan.dry_diff(before, after)
    assert not result["equivalent"] and (result["changed"] or result["problems"])


def test_dry_diff_fails_when_another_matcher_changes():
    before = live()
    after = converted(before)
    after["pathMatchers"][0]["defaultService"] = ROOT + "other"
    assert wave_plan.dry_diff(before, after)["problems"] == ["the maps differ outside the api.omi.me path matcher and tests"]


def test_convert_refuses_an_unattributable_apid_rule_or_unknown_fields():
    with pytest.raises(ValueError):
        converted(live({"paths": ["/v1/x"], "service": canary.TARGET, "customErrorResponsePolicy": {}}))
    with pytest.raises(ValueError, match="already holds route rules"):
        converted(converted(live()))


def test_limits_are_counted_and_enforced():
    m = api(converted(live()))
    assert urlmap.counts(m) == {"rules": 11, "predicates": 11, "pathTemplateMatch": 0}
    big = deepcopy(m)
    big["routeRules"] += [{"priority": 10 + i, "matchRules": [{"pathTemplateMatch": f"/t{i}/{{id=*}}"}], "service": "s"}
                          for i in range(101)]
    with pytest.raises(ValueError, match="limits"):
        urlmap.check_limits(big)
    clash = deepcopy(m)
    clash["routeRules"][1]["priority"] = clash["routeRules"][0]["priority"]
    with pytest.raises(ValueError, match="unique"):
        urlmap.check_limits(clash)


def test_cli_convert_and_diff(tmp_path):
    (tmp_path / "live.json").write_text(json.dumps(live(canary.rule(100))))
    cli = [sys.executable, HERE / "wave_plan.py"]
    out = subprocess.check_output([*cli, "convert", tmp_path / "live.json"])
    (tmp_path / "after.json").write_text(out.decode())
    assert json.loads(subprocess.check_output([*cli, "diff", tmp_path / "live.json", tmp_path / "after.json"]))["equivalent"]
    broken = json.loads(out)
    api(broken)["defaultService"] = SYNC
    (tmp_path / "after.json").write_text(json.dumps(broken))
    assert subprocess.run([*cli, "diff", tmp_path / "live.json", tmp_path / "after.json"], capture_output=True).returncode == 1


# --- canary.py and wave_plan.py on route rules -----------------------------------------------

def test_update_policy_walks_every_stage_on_route_rules_get_only():
    start = converted(live())
    snap = start
    for before, after in zip(canary.STAGES, canary.STAGES[1:]):
        snap = apply(snap, canary.plan(snap, before, after))
        assert canary.current_weight(snap) == after
        assert apply(snap, canary.plan(snap, after, 0))["pathMatchers"] == start["pathMatchers"]
    m = api(snap)
    assert urlmap.resolve(m, "GET", canary.PATH) == {"service": canary.TARGET}
    # Other methods and preflights stay on Python.
    assert urlmap.resolve(m, "POST", canary.PATH) == {"service": canary.INCUMBENT}
    assert urlmap.resolve(m, "OPTIONS", canary.PATH) == {"service": canary.INCUMBENT}


def test_a_carried_rule_steps_back_to_zero_and_forward_in_the_method_scoped_form():
    snap = converted(live(canary.rule(100)))
    assert canary.current_weight(snap) == 100
    snap = apply(snap, canary.plan(snap, 100, 0))
    assert canary.current_weight(snap) == 0
    snap = apply(snap, canary.plan(snap, 0, 1))
    (rule,) = [r for r in api(snap)["routeRules"] if r.get("description") == canary.DESCRIPTION]
    assert rule["matchRules"] == [{"fullPathMatch": canary.PATH, "headerMatches": [{"headerName": ":method", "exactMatch": "GET"}]}]


@pytest.fixture
def cards_budget_accepted(monkeypatch):
    # Simulate the future budget decision only in route-shape and inverse tests.
    monkeypatch.delitem(wave_plan.CONTRACT["routePreconditions"]["developer-cards"], "blocked")


@pytest.mark.parametrize("name", NAMES)
def test_each_wave_walks_on_route_rules_with_one_match_rule_per_method(name, cards_budget_accepted):
    start = converted(live(canary.rule(100)))
    snap = start
    st = wave_plan.stages(wave_plan.wave(name))  # receipts-wait has its own stages
    for before, after in zip(st, st[1:]):
        snap = apply(snap, wave_plan.plan(snap, name, before, after,
                                          apid_timeout_seconds=130, apid_manifest=upload_manifest(name) if name in ("sync-upload", "developer-cards") else None))
        assert wave_plan.current_weight(snap, name) == after
        assert apply(snap, wave_plan.plan(snap, name, after, 0))["pathMatchers"] == start["pathMatchers"]
    w = wave_plan.wave(name)
    (rule,) = [r for r in api(snap)["routeRules"] if r.get("description") == f"apid wave {name}"]
    assert len(rule["matchRules"]) == len(w["routes"])
    m = api(snap)
    for r in w["routes"]:
        probe = urlmap.sample(wave_plan.url_path(r))
        if wave_plan.predicates(r):
            # A predicated route moves only the requests its predicates select; its bare path stays.
            assert urlmap.resolve(m, r["method"], probe) == {"service": wave_plan.incumbent(w)}
            (match,) = urlmap.native_matches([(r["method"], wave_plan.url_path(r), wave_plan.predicates(r))])
            probe = urlmap.predicate_sample(urlmap.match_path(match), match)
        probe, headers = (probe, ()) if isinstance(probe, str) else probe
        assert urlmap.resolve(m, r["method"], probe, headers) == {"service": canary.TARGET}
        own = {x["method"] for x in w["routes"] if wave_plan.url_path(x) == wave_plan.url_path(r)}
        for method in {"POST", "PATCH", "DELETE", "OPTIONS"} - own:  # 2D and receipts-wait move POSTs
            assert urlmap.resolve(m, method, probe) == {"service": wave_plan.incumbent(w)}
    assert canary.current_weight(snap) == 100


def test_head_moves_only_where_apid_mounts_it():
    snap = converted(live())
    snap = apply(snap, wave_plan.plan(snap, "2B", 0, 10))
    m = api(snap)
    heads = [mr for r in m["routeRules"] for mr in r["matchRules"]
             if mr.get("headerMatches") == [{"headerName": ":method", "exactMatch": "HEAD"}]]
    assert heads == [{"fullPathMatch": "/v1/health", "headerMatches": [{"headerName": ":method", "exactMatch": "HEAD"}]}]


def test_native_matches_take_partial_segment_prefixes_and_never_options():
    assert urlmap.native_matches([("GET", "/v2/sync-local-files/bp_go_*")]) == [
        {"prefixMatch": "/v2/sync-local-files/bp_go_", "headerMatches": [{"headerName": ":method", "exactMatch": "GET"}]}]
    with pytest.raises(ValueError, match="OPTIONS"):
        urlmap.native_matches([("OPTIONS", "/v1/x")])
    assert not urlmap.path_rule_expressible("/v2/sync-local-files/bp_go_*")


def test_route_mode_plan_refuses_to_move_another_services_requests():
    snap = converted(live())
    # A managed prefix that covered another service's path would move it: refused.
    m = api(snap)
    routes = [("GET", "/v1/sync/*")]
    with pytest.raises(ValueError, match="fall through|also move"):
        urlmap.managed_plan(m, routes, 500, "apid test", 10, canary.INCUMBENT, canary.TARGET)
    with pytest.raises(ValueError, match="does not fall through"):
        urlmap.managed_weight(m, [("GET", "/v1/sync/audio/x")], 500, "apid test", (0, 10, 100), canary.INCUMBENT, canary.TARGET)


def test_route_mode_refuses_drift_and_priority_clashes():
    snap = apply(converted(live()), wave_plan.plan(converted(live()), "2A", 0, 10))
    drifted = deepcopy(snap)
    rule = next(r for r in api(drifted)["routeRules"] if r.get("description") == "apid wave 2A")
    rule["matchRules"].pop()
    with pytest.raises(ValueError, match="reviewed form"):
        wave_plan.current_weight(drifted, "2A")
    clash = converted(live())
    api(clash)["routeRules"].append({"priority": wave_plan.priority("2A"), "matchRules": [{"fullPathMatch": "/z"}], "service": SYNC})
    with pytest.raises(ValueError, match="priority"):
        wave_plan.current_weight(clash, "2A")


def test_path_mode_refuses_a_path_rules_cannot_express(monkeypatch):
    w = deepcopy(wave_plan.wave("2A"))
    w["routes"] = [{"unit": "updates", "method": "GET", "pattern": "/v2/x/{id}", "urlPath": "/v2/x/bp_*"}]
    monkeypatch.setitem(wave_plan.WAVES, "2A", w)
    # Path rules cannot hold the wave, so it is not live there, and planning it refuses.
    assert wave_plan.current_weight(live(), "2A") == 0
    with pytest.raises(ValueError, match="cannot express"):
        wave_plan.plan(live(), "2A", 0, 10)


def test_guard_reads_route_rules():
    snap = converted(live(canary.rule(100)))
    snap = apply(snap, wave_plan.plan(snap, "2B", 0, 10))
    assert "action-items" in wave_plan.guard(snap, wave_plan.wave("2B")["allowlist"])["routed"]
    with pytest.raises(ValueError, match="would drop"):
        wave_plan.guard(snap, wave_plan.wave("2A")["allowlist"])
    api(snap)["routeRules"].append({"priority": 7, "matchRules": [{"fullPathMatch": "/v1/rogue"}], "service": canary.TARGET})
    with pytest.raises(ValueError, match="outside every reviewed stage"):
        wave_plan.guard(snap, wave_plan.wave("2C")["allowlist"])


CHECK_MARKS = wave_plan.check_deletion_marks
# P1 asks the list for recordings in progress only.
MARKED = [n for n in NAMES if n != "P1" and wave_plan.CARD_ROUTES & {wave_plan.route_key(r) for r in wave_plan.wave(n)["routes"]}]


def apid_that_marks(*routes):
    """A release whose pod names these routes."""
    release = subprocess.check_output(["helm", "template", "dark", HERE, "-f", HERE / "values-prod.yaml",
                                       "--set-string", "image.digest=sha256:" + "a" * 64], text=True)
    release, count = re.subn(r"(omi\.ai/deletion-marks: ).*", lambda m: m[1] + json.dumps(", ".join(routes)), release)
    assert count == 1
    return release


@pytest.mark.parametrize("name", MARKED)
def test_no_conversation_is_routed_to_an_apid_that_would_show_deleted_lines(monkeypatch, cards_budget_accepted, name):
    w = wave_plan.wave(name)
    routes = {wave_plan.route_key(r) for r in w["routes"]} & wave_plan.CARD_ROUTES
    ready = apid_that_marks(*routes)
    refused = [apid_that_marks(), ready.replace("omi.ai/deletion-marks", "omi.ai/other"),
               *(apid_that_marks(*(routes - {one}), "GET /other") for one in routes)]
    monkeypatch.setattr(wave_plan, "check_upload_install", lambda *_, **__: None)
    monkeypatch.setattr(wave_plan, "apid_install_drift", lambda *_: [])
    start = served = converted(live(canary.rule(100)))
    stages = wave_plan.stages(w)
    for before, after in zip(stages, stages[1:]):
        served = apply(served, wave_plan.plan(served, name, before, after, apid_timeout_seconds=130))
    monkeypatch.setattr(wave_plan, "check_deletion_marks", CHECK_MARKS)

    def plan(manifest):
        return wave_plan.plan(start, name, *stages[:2], apid_manifest=manifest, apid_timeout_seconds=130)
    assert plan(ready) and wave_plan.guard(served, w["allowlist"], ready)
    # The map of before a conversion can send conversations to apid as well.
    back = lambda manifest: wave_plan.restore(served, start, manifest)
    assert api(back(ready)) == api(served)
    with pytest.raises(ValueError, match="pass --apid-manifest"):
        plan(None)
    for manifest in refused:
        with pytest.raises(ValueError, match="does not leave deleted lines out of"):
            plan(manifest)
        # Nor does an install or a rollback put one behind a live route, unless apid is all that route has.
        if routes <= set(REAL_GRADUATED(w)):
            assert wave_plan.guard(served, w["allowlist"], manifest) and back(manifest)
        else:
            for other in (back, lambda manifest: wave_plan.guard(served, w["allowlist"], manifest)):
                with pytest.raises(ValueError, match="does not leave deleted lines out of"):
                    other(manifest)
    assert wave_plan.plan(served, name, stages[-1], 0)  # The way back needs no reader.


def test_a_rule_that_dropped_the_query_of_its_wave_is_no_stage_of_it():
    """P1 moves the polls for recordings in progress. The same rule without its query would move the whole list."""
    start = converted(live(canary.rule(100)))
    served = apply(start, wave_plan.plan(start, "P1", 0, wave_plan.stages(wave_plan.wave("P1"))[1]))
    allowlist = wave_plan.wave("P1")["allowlist"]
    assert wave_plan.guard(served, allowlist) and wave_plan.restore(served, start)
    wide = deepcopy(served)
    mine, = [r for r in api(wide)["routeRules"] if r.get("description") == wave_plan.description("P1")]
    mine["matchRules"] = [{"fullPathMatch": "/v1/conversations"}]
    for refused in (lambda: wave_plan.guard(wide, allowlist), lambda: wave_plan.restore(wide, start), lambda: wave_plan.current_weight(wide, "P1")):
        with pytest.raises(ValueError, match="differs from every reviewed form"):
            refused()


def test_restore_refuses_a_rule_to_apid_that_no_wave_owns():
    start = converted(live(canary.rule(100)))
    saved = deepcopy(start)
    api(saved)["routeRules"].append({"priority": 7, "matchRules": [{"fullPathMatch": "/v1/folders/abc/conversations"}], "service": canary.TARGET})
    with pytest.raises(ValueError, match="outside every reviewed stage"):
        wave_plan.restore(saved, start)


def test_restore_puts_back_only_the_api_matcher_and_keeps_later_changes_elsewhere():
    saved = live(canary.rule(100))
    now = {**converted(saved), "fingerprint": "after"}
    # Another release changed apps.omi.me after the conversion; the rollback must keep it.
    now["pathMatchers"][0]["defaultService"] = ROOT + "apps-v2-be"
    now["tests"].insert(0, {"host": "apps.omi.me", "path": "/", "service": ROOT + "apps-v2-be"})
    back = wave_plan.restore(saved, now)
    assert back["fingerprint"] == "after"
    assert back["pathMatchers"][0]["defaultService"] == ROOT + "apps-v2-be"
    assert back["pathMatchers"][1] == saved["pathMatchers"][1]
    assert back["tests"] == [{"host": "apps.omi.me", "path": "/", "service": ROOT + "apps-v2-be"}]
    assert not {"kind", "id", "selfLink", "creationTimestamp"} & set(back)
    result = wave_plan.dry_diff(now, back)
    assert result["problems"] == [] and api(back) == api(saved)
    with pytest.raises(ValueError):
        wave_plan.restore(saved, {**now, "name": "other"})


def test_restore_refuses_when_another_host_selects_the_saved_matcher():
    saved = live()
    now = converted(saved)
    # Matcher names reassigned since the save: api.omi.me moved to a new matcher, and the old
    # name now serves another host. Writing the saved matcher back would reroute that host.
    now["hostRules"][1]["pathMatcher"] = "api-v2"
    api_v2 = {**deepcopy(now["pathMatchers"][1]), "name": "api-v2"}
    now["pathMatchers"].append(api_v2)
    now["hostRules"].append({"hosts": ["beta.omi.me"], "pathMatcher": "api-omi-me"})
    with pytest.raises(ValueError, match="serves"):
        wave_plan.restore(saved, now)
    # An extra host on the same matcher is a change too.
    now = converted(saved)
    now["hostRules"][1]["hosts"].append("api2.omi.me")
    with pytest.raises(ValueError):
        wave_plan.restore(saved, now)


def test_restore_never_sends_a_graduated_route_back_to_python(monkeypatch):
    monkeypatch.setitem(canary.CONTRACT, "graduated", True)
    saved = live()  # before update-policy reached apid
    with pytest.raises(ValueError, match=r"graduated routes back to Python in \['update-policy'\]"):
        wave_plan.restore(saved, converted(saved))
    saved = live(canary.rule(100))
    assert api(wave_plan.restore(saved, converted(saved))) == api(saved)
    monkeypatch.setattr(wave_plan, "graduated", REAL_GRADUATED)
    with pytest.raises(ValueError, match="2B"):
        wave_plan.restore(saved, converted(saved))


def test_restore_drops_the_tests_key_when_none_remain():
    saved = live()
    assert "tests" not in wave_plan.restore(saved, converted(saved))


# --- Plans keep the map's tests true (Google rejects an update whose tests fail) -----------------

def assert_tests_hold(snap):
    m = api(snap)
    assert urlmap.test_failures("api.omi.me", m, snap.get("tests", [])) == []
    mine = [t for t in snap["tests"] if t["host"] == "api.omi.me"]
    assert mine == urlmap.tests("api.omi.me", m)
    assert len({t["path"] for t in mine}) == len(mine)  # two rules can sample one path


def test_every_stage_and_inverse_keeps_every_test_true(cards_budget_accepted):
    """From the live shape (update-policy carried at 100), every update-policy stage and its
    inverse, then every wave stage and its inverse, leave only tests the resolver agrees with."""
    snap = converted(live(canary.rule(100)))
    snap["tests"].insert(0, {"host": "apps.omi.me", "path": "/", "service": ROOT + "apps-be"})
    assert_tests_hold(snap)
    seen = 0
    snap = apply(snap, canary.plan(snap, 100, 0))  # the emergency inverse on the converted map
    assert_tests_hold(snap)
    assert canary.PATH not in {t["path"] for t in snap["tests"]}
    for before, after in zip(canary.STAGES, canary.STAGES[1:]):
        snap = apply(snap, canary.plan(snap, before, after))
        assert_tests_hold(snap)
        assert_tests_hold(apply(snap, canary.plan(snap, after, 0)))
        seen += 2
    for name in NAMES:
        st = wave_plan.stages(wave_plan.wave(name))
        for before, after in zip(st, st[1:]):
            snap = apply(snap, wave_plan.plan(snap, name, before, after,
                                              apid_timeout_seconds=130, apid_manifest=upload_manifest(name) if name in ("sync-upload", "developer-cards") else None))
            assert_tests_hold(snap)
            assert_tests_hold(apply(snap, wave_plan.plan(snap, name, after, 0)))
            seen += 2
    assert seen == 2 * (len(canary.STAGES) - 1) + 2 * sum(len(wave_plan.stages(wave_plan.wave(n))) - 1 for n in NAMES)
    assert snap["tests"][0] == {"host": "apps.omi.me", "path": "/", "service": ROOT + "apps-be"}


def test_a_stale_test_is_caught():
    """The audit's case: dropping the update-policy rule but keeping its test fails."""
    snap = converted(live(canary.rule(100)))
    patch = canary.plan(snap, 100, 0)
    stale = {**snap, "pathMatchers": patch["pathMatchers"]}  # the old plan body: no tests
    assert urlmap.test_failures("api.omi.me", api(stale), stale["tests"])
    assert wave_plan.dry_diff(snap, stale)["problems"]


def test_a_method_scoped_rule_gets_no_test():
    snap = converted(live())
    snap = apply(snap, canary.plan(snap, 0, 1))
    for w in canary.STAGES[2:]:
        snap = apply(snap, canary.plan(snap, canary.STAGES[canary.STAGES.index(w) - 1], w))
    # GET reaches apid, POST reaches backend: no single service a methodless test could assert.
    assert canary.PATH not in {t["path"] for t in snap["tests"]}


# --- Query and header predicates (route rules only) ----------------------------------------------
# URL-map reference (docs.cloud.google.com/compute/docs/reference/rest/v1/urlMaps, read
# 2026-12-15): "RouteRules are evaluated in order of priority, from the lowest to highest
# number"; "The first rule that matches the request is applied"; matchRules "has OR semantics";
# "predicates within a given matchRule have AND semantics"; a query parameter "must exist in the
# request, in the absence of which the request match fails"; "Only one of presentMatch,
# exactMatch, or regexMatch must be set". Regexes are RE2 (url-map-concepts). The reference is
# silent on decoding query values (`+`, `%2B`), on repeated parameters and on whether a regex
# must cover the whole value: those shapes are unverified and resolve to `unverified`.

POLL = {"queryParameterMatches": [{"name": "statuses", "exactMatch": "in_progress"},
                                  {"name": "limit", "exactMatch": "1"}]}
APID, PY = {"service": canary.TARGET}, {"service": canary.INCUMBENT}


def poll_matcher(*extra_rules):
    return {"defaultService": canary.INCUMBENT, "routeRules": [
        *extra_rules,
        {"priority": 10, "matchRules": urlmap.native_matches([("GET", "/v1/conversations", POLL)]), "service": canary.TARGET},
    ]}


@pytest.mark.parametrize("url,want", [
    ("/v1/conversations?statuses=in_progress&limit=1", APID),
    ("/v1/conversations?limit=1&statuses=in_progress", APID),               # order does not matter
    ("/v1/conversations?statuses=in_progress&limit=1&offset=0", APID),      # other parameters do not stop it
    ("/v1/conversations?statuses=in_progress", PY),                         # absent parameter: no match
    ("/v1/conversations?statuses=in_progress&limit=10", PY),
    ("/v1/conversations?statuses=in_progress,completed&limit=1", PY),
    ("/v1/conversations?statuses=&limit=1", PY),
    ("/v1/conversations?limit=1", PY),
    ("/v1/conversations", PY),                                              # the default Home page
    ("/v1/conversations/?statuses=in_progress&limit=1", PY),                # another path
])
def test_query_predicates_and_with_the_path_and_method(url, want):
    m = poll_matcher()
    assert urlmap.resolve(m, "GET", url) == want
    for method in ("HEAD", "POST", "OPTIONS"):
        assert urlmap.resolve(m, method, url) == PY


def test_header_predicates_exact_regex_and_present():
    preds = {"headerMatches": [{"headerName": "X-App-Platform", "exactMatch": "ios"},
                               {"headerName": "x-app-version", "regexMatch": "1\\.[0-9]+"},
                               {"headerName": "x-poll", "presentMatch": True}]}
    m = {"defaultService": "py", "routeRules": [{"priority": 1, "matchRules": [
        {"fullPathMatch": "/a", "headerMatches": [{"headerName": ":method", "exactMatch": "GET"}, *preds["headerMatches"]]}],
        "service": "go"}]}
    ok = (("x-app-platform", "ios"), ("X-App-Version", "1.2"), ("x-poll", ""))  # present with no value
    assert urlmap.resolve(m, "GET", "/a", ok) == {"service": "go"}
    assert urlmap.resolve(m, "GET", "/a", ok[:2]) == {"service": "py"}                       # x-poll absent
    assert urlmap.resolve(m, "GET", "/a", (("x-app-platform", "android"), *ok[1:])) == {"service": "py"}
    assert urlmap.resolve(m, "GET", "/a", (ok[0], ("x-app-version", "2.0"), ok[2])) == {"service": "py"}
    # One header twice: matched as first, last, any or joined is not stated.
    assert urlmap.resolve(m, "GET", "/a", (*ok, ("x-app-platform", "android"))) == {"unverified": ["go", "py"]}
    assert urlmap.counts(m)["predicates"] == 1 + 4


def test_rules_apply_in_priority_order_and_any_match_rule_suffices():
    home = {"priority": 5, "matchRules": [
        {"fullPathMatch": "/v1/conversations", "queryParameterMatches": [{"name": "offset", "regexMatch": "[1-9][0-9]*"}]},
        {"fullPathMatch": "/v1/conversations", "headerMatches": [{"headerName": "x-home", "presentMatch": True}]},
    ], "service": canary.INCUMBENT}
    m = poll_matcher(home)
    assert urlmap.resolve(m, "GET", "/v1/conversations?statuses=in_progress&limit=1") == APID
    assert urlmap.resolve(m, "GET", "/v1/conversations?statuses=in_progress&limit=1&offset=20") == PY
    assert urlmap.resolve(m, "GET", "/v1/conversations?statuses=in_progress&limit=1", (("x-home", "1"),)) == PY
    # The same rules in the other order: the poll rule wins.
    home["priority"] = 50
    assert urlmap.resolve(m, "GET", "/v1/conversations?statuses=in_progress&limit=1&offset=20") == APID


BOTH = {"unverified": ["go", "py"]}


@pytest.mark.parametrize("url,want", [
    # Plain values read one way only.
    ("/v1/conversations?statuses=in_progress&limit=1", {"service": "go"}),
    # The same value twice agrees under every reading.
    ("/v1/conversations?statuses=in_progress&limit=1&limit=1", {"service": "go"}),
    # Repeated with another value: first, last or any is not stated. Unverified.
    ("/v1/conversations?statuses=in_progress&limit=1&limit=50", BOTH),
    ("/v1/conversations?statuses=in_progress&limit=50&limit=1", BOTH),
    # Percent-encoding: matched raw or decoded is not stated. Unverified.
    ("/v1/conversations?statuses=in%5Fprogress&limit=1", BOTH),
    ("/v1/conversations?statuses=in_progress&limit=%31", BOTH),
    # Decoded or not, `+`, `%2B` and `%20` never make `in_progress` or `1`: Python either way.
    ("/v1/conversations?statuses=in+progress&limit=1", {"service": "py"}),
    ("/v1/conversations?statuses=in_progress%2B&limit=1", {"service": "py"}),
    ("/v1/conversations?statuses=in_progress&limit=1+", {"service": "py"}),
])
def test_repeated_and_encoded_query_values_are_unverified(url, want):
    m = {"defaultService": "py", "routeRules": [
        {"priority": 10, "matchRules": urlmap.native_matches([("GET", "/v1/conversations", POLL)]), "service": "go"}]}
    assert urlmap.resolve(m, "GET", url) == want


@pytest.mark.parametrize("value,url,want", [
    # A value that holds `+`: raw it matches `a+b`, form-decoded it is `a b`.
    ("a+b", "/x?q=a+b", {"unverified": ["go", "py"]}),
    # `%2B` decodes to `+`: raw it is not `a+b`, decoded it is.
    ("a+b", "/x?q=a%2Bb", {"unverified": ["go", "py"]}),
    ("a b", "/x?q=a+b", {"unverified": ["go", "py"]}),
    ("a b", "/x?q=a%20b", {"unverified": ["go", "py"]}),
])
def test_plus_and_percent_2b_read_both_ways(value, url, want):
    m = {"defaultService": "py", "routeRules": [{"priority": 1, "matchRules": [
        {"fullPathMatch": "/x", "queryParameterMatches": [{"name": "q", "exactMatch": value}]}], "service": "go"}]}
    assert urlmap.resolve(m, "GET", url) == want


def test_a_regex_covering_part_of_a_value_is_unverified():
    m = {"defaultService": "py", "routeRules": [{"priority": 1, "matchRules": [
        {"fullPathMatch": "/x", "queryParameterMatches": [{"name": "limit", "regexMatch": "1"}]}], "service": "go"}]}
    assert urlmap.resolve(m, "GET", "/x?limit=1") == {"service": "go"}
    assert urlmap.resolve(m, "GET", "/x?limit=10") == {"unverified": ["go", "py"]}
    anchored = deepcopy(m)
    anchored["routeRules"][0]["matchRules"][0]["queryParameterMatches"][0]["regexMatch"] = "^1$"
    assert urlmap.resolve(anchored, "GET", "/x?limit=10") == {"service": "py"}


def test_path_rules_never_read_the_query_or_headers():
    m = api(live())
    for url in ("/v1/conversations?statuses=in_progress&limit=1", "/v1/mcp?limit=1&limit=2", "/v1/mcp?q=a%2Bb"):
        for method in urlmap.METHODS:
            assert urlmap.resolve(m, method, url, (("x-a", "1"), ("x-a", "2"))) == urlmap.resolve(m, method, url.split("?")[0])


def poll_wave(monkeypatch, name="poll-test"):
    # A neutral path: the real poll paths carry the conversation-reads backend precondition.
    base = deepcopy(wave_plan.wave("2A"))
    w = {**base, "name": name, "routes": [{**base["routes"][0], "method": "GET", "pattern": "/v1/poll-test", **POLL}]}
    monkeypatch.setitem(wave_plan.WAVES, name, w)
    return w


def test_path_mode_refuses_a_predicated_wave(monkeypatch):
    poll_wave(monkeypatch)
    st = wave_plan.stages(wave_plan.wave("poll-test"))
    with pytest.raises(ValueError, match="queryParameterMatches"):
        wave_plan.plan(live(), "poll-test", st[0], st[1])


def test_a_predicated_wave_walks_every_stage_on_route_rules(monkeypatch):
    w = poll_wave(monkeypatch)
    start = converted(live(canary.rule(100)))
    snap = start
    st = wave_plan.stages(w)
    for before, after in zip(st, st[1:]):
        snap = apply(snap, wave_plan.plan(snap, "poll-test", before, after))
        assert wave_plan.current_weight(snap, "poll-test") == after
        assert_tests_hold(snap)
        assert apply(snap, wave_plan.plan(snap, "poll-test", after, 0))["pathMatchers"] == start["pathMatchers"]
    (rule,) = [r for r in api(snap)["routeRules"] if r.get("description") == "apid wave poll-test"]
    assert rule["matchRules"] == [{"fullPathMatch": "/v1/poll-test",
                                   "headerMatches": [{"headerName": ":method", "exactMatch": "GET"}], **POLL}]
    m = api(snap)
    assert urlmap.resolve(m, "GET", "/v1/poll-test?statuses=in_progress&limit=1") == APID
    for url in ("/v1/poll-test", "/v1/poll-test?limit=25&offset=0", "/v1/poll-test?statuses=in_progress"):
        assert urlmap.resolve(m, "GET", url) == PY
    assert urlmap.resolve(m, "POST", "/v1/poll-test?statuses=in_progress&limit=1") == PY
    # No URL-map test asserts the predicated request (a test holds a path, no query).
    assert not [t for t in snap["tests"] if "?" in t["path"]]
    assert urlmap.counts(m)["predicates"] == urlmap.counts(api(start))["predicates"] + 4


def test_dry_diff_shows_the_predicated_request_and_its_unverified_shapes(monkeypatch):
    poll_wave(monkeypatch)
    before = converted(live(canary.rule(100)))
    after = before
    st = wave_plan.stages(wave_plan.wave("poll-test"))
    for a, b in zip(st, st[1:]):
        after = apply(after, wave_plan.plan(after, "poll-test", a, b))
    result = wave_plan.dry_diff(before, after)
    apid = canary.TARGET.rsplit("/", 1)[-1]
    moved = [c for c in result["changed"] if "unverified" not in c]
    assert moved == [f"GET /v1/poll-test?statuses=in_progress&limit=1: {canary.INCUMBENT.rsplit('/', 1)[-1]} -> {apid}"]
    assert result["problems"] == [] and not result["equivalent"]
    unverified = result["unverified"]
    assert set(c.split(":")[0] for c in result["changed"]) - {moved[0].split(":")[0]} == set(u.split(":")[0] for u in unverified)
    assert any("limit=1&limit=other" in u for u in unverified)
    assert any("limit=other&limit=1" in u for u in unverified)
    assert any("limit=%31" in u for u in unverified)
    assert not any(u.startswith(("POST", "OPTIONS")) for u in unverified)
    # `+` and `%2B` around these values read as Python under every reading, so not listed.
    assert not any("%2B" in u or "1+" in u for u in unverified)


def test_a_predicated_plan_refuses_to_move_another_request(monkeypatch):
    m = api(converted(live()))
    other = {"priority": 400, "description": "x", "matchRules": [
        {"fullPathMatch": "/v1/conversations", "queryParameterMatches": [{"name": "limit", "exactMatch": "1"}]}],
        "service": SYNC}
    m["routeRules"] = sorted([*m["routeRules"], other], key=lambda r: r["priority"])
    # Another owner's predicated rule on the same path is not claimed, and it intercepts the poll.
    assert urlmap.managed_rules(m, "apid test", {"/v1/conversations"}) == []
    with pytest.raises(ValueError, match="fall through"):
        urlmap.managed_weight(m, [("GET", "/v1/conversations", POLL)], 300, "apid test", (0, 10, 100), canary.INCUMBENT, canary.TARGET)
    # A plan keeps that rule; the only requests it moves are its own and their unverified shapes.
    planned = urlmap.managed_plan(m, [("GET", "/v1/conversations", POLL)], 300, "apid test", 10, canary.INCUMBENT, canary.TARGET)
    assert other in planned["routeRules"]


def test_native_matches_emit_query_and_header_predicates_after_the_method():
    preds = {**POLL, "headerMatches": [{"headerName": "x-poll", "presentMatch": True}]}
    assert urlmap.native_matches([("GET", "/v1/conversations/{id}", preds)]) == [{
        "pathTemplateMatch": "/v1/conversations/{id=*}",
        "headerMatches": [{"headerName": ":method", "exactMatch": "GET"}, {"headerName": "x-poll", "presentMatch": True}],
        **POLL}]
    with pytest.raises(ValueError):
        urlmap.native_matches([("GET", "/a", {"pathMatch": "/b"})])
    with pytest.raises(ValueError):
        urlmap.native_matches([("GET", "/a", {"queryParameterMatches": [{"name": "q", "regexMatch": "\\1"}]})])


def test_a_regex_predicate_is_resolved_but_never_emitted_or_sampled():
    """Panel F1: a regexMatch selects requests no sampler produces, so a plan or dry diff holding
    one could not check them. Wave routes refuse it; a map holding one refuses to be sampled."""
    with pytest.raises(ValueError, match="exactMatch or presentMatch"):
        urlmap.native_matches([("GET", "/v1/x", {"queryParameterMatches": [{"name": "offset", "regexMatch": "[1-9][0-9]*"}]})])
    m = api(converted(live()))
    m["routeRules"].append({"priority": 400, "matchRules": [
        {"fullPathMatch": "/v1/x", "queryParameterMatches": [{"name": "offset", "regexMatch": "[1-9][0-9]*"}]}], "service": SYNC})
    assert urlmap.resolve(m, "GET", "/v1/x?offset=20") == {"service": SYNC}
    with pytest.raises(ValueError, match="cannot sample regexMatch"):
        urlmap.rule_samples(m)


def test_sample_values_are_percent_encoded():
    """Panel F2: a value holding `&`, a space or `+` is sampled encoded, and its spellings parse."""
    preds = {"queryParameterMatches": [{"name": "q", "exactMatch": "a&b c+d"}]}
    (m,) = urlmap.native_matches([("GET", "/x", preds)])
    url = urlmap.predicate_sample("/x", m)
    assert url == "/x?q=a%26b%20c%2Bd"
    rules = {"defaultService": "py", "routeRules": [{"priority": 1, "matchRules": [m], "service": "go"}]}
    assert urlmap.resolve(rules, "GET", url) == {"unverified": ["go", "py"]}  # raw it is not `a&b c+d`
    edges = urlmap.edge_samples("/x", m)
    assert "/x?q=a%26b+c%2Bd" in edges and "/x?q=%61%26b%20c%2Bd" in edges


def test_a_partial_segment_prefix_with_predicates_plans():
    """Panel F3: every sampler uses one path per matchRule, so the plan's own request is not
    mistaken for another's."""
    m = api(converted(live()))
    routes = [("GET", "/v2/sync-local-files/bp_go_*", {"queryParameterMatches": [{"name": "statuses", "exactMatch": "in_progress"}]})]
    planned = urlmap.managed_plan(m, routes, 300, "apid test", 10, canary.INCUMBENT, canary.TARGET)
    assert urlmap.managed_weight(planned, routes, 300, "apid test", (0, 10, 100), canary.INCUMBENT, canary.TARGET) == 10


# --- The poll waves (P1, P2) ---------------------------------------------------------------------
# The Home list stays on Python until its owner closes cutoff_missing and query_invalid: every
# default-Home page, from any client, falls through to backend at every stage.

HOME_PAGES = [
    "/v1/conversations", "/v1/conversations?limit=25&offset=0", "/v1/conversations?limit=50&offset=50",
    "/v1/conversations?statuses=processing,completed&limit=25", "/v1/conversations?cursor=abc&limit=25",
    "/v1/conversations?include_discarded=false&limit=1", "/v1/conversations?statuses=in_progress",
    "/v1/conversations?limit=1", "/v1/conversations?statuses=in_progress&limit=2",
    "/v1/conversations?statuses=in_progress,processing&limit=1",
    # P1 takes offset exact 0: a poll with offset > 0 (Go refuses it) or none stays on Python.
    "/v1/conversations?statuses=in_progress&limit=1&offset=20", "/v1/conversations?statuses=in_progress&limit=1",
]
CLIENTS = [(), (("X-App-Platform", "ios"),), (("X-App-Platform", "android"),),
           (("X-Omi-Home-Page-Mode", "indexed"), ("X-Omi-Home-List-Transcript", "1"))]


def walked(*names):
    snap = converted(live(canary.rule(100)))
    for name in names:
        st = wave_plan.stages(wave_plan.wave(name))
        for a, b in zip(st, st[1:]):
            snap = apply(snap, wave_plan.plan(snap, name, a, b))
            yield b, api(snap)


def test_the_poll_waves_move_only_the_polls_and_never_a_home_page():
    for weight, m in walked("P1", "P2"):
        for url in HOME_PAGES:
            for headers in CLIENTS:
                assert urlmap.resolve(m, "GET", url, headers) == {"service": canary.INCUMBENT}, (weight, url, headers)
        for url in ("/v1/conversations/abc", "/v1/conversations/abc?status_poll=0", "/v1/conversations/abc?status_poll=true",
                    "/v1/conversations/abc?include_translations=true", "/v1/conversations/count",
                    "/v1/conversations/abc/photos?status_poll=1", "/v1/conversations/count?status_poll=1",
                    "/v1/conversations/hidden-noise-counts?status_poll=1"):
            assert urlmap.resolve(m, "GET", url) == {"service": canary.INCUMBENT}, (weight, url)
        live_waves = {r.get("description") for r in m["routeRules"]}
        moved = [u for name, u in (("P1", "/v1/conversations?statuses=in_progress&limit=1&offset=0"),
                                   ("P2", "/v1/conversations/abc?status_poll=1")) if f"apid wave {name}" in live_waves]
        for url in moved:
            target = urlmap.resolve(m, "GET", url)
            assert target == {"service": canary.TARGET} or canary.TARGET in json.dumps(target), (weight, url)
            for method in ("HEAD", "POST", "DELETE", "OPTIONS"):
                assert urlmap.resolve(m, method, url) == {"service": canary.INCUMBENT}


# --- Guards: requests on a wave's path that stay on Python at every weight ----------------------

GUARD_ROUTE = {"unit": "updates", "method": "GET", "pattern": "/v1/guard-test", **POLL}
OFFSET_GUARD = {"method": "GET", "pattern": "/v1/guard-test", "queryParameterMatches": [{"name": "offset", "presentMatch": True}]}
MODE_GUARDS = [{"method": "GET", "pattern": "/v1/guard-test",
                "headerMatches": [{"headerName": "X-Omi-Home-Page-Mode", "exactMatch": v}]} for v in ("auto", "indexed")]
POLL_URL = "/v1/guard-test?statuses=in_progress&limit=1"


def guard_wave(monkeypatch, guards=(OFFSET_GUARD,), name="guard-test"):
    w = {**deepcopy(wave_plan.wave("2A")), "name": name, "routes": [GUARD_ROUTE], "guards": list(guards)}
    monkeypatch.setitem(wave_plan.WAVES, name, w)
    return w


def walk(snap, name):
    st = wave_plan.stages(wave_plan.wave(name))
    for a, b in zip(st, st[1:]):
        snap = apply(snap, wave_plan.plan(snap, name, a, b))
        yield b, snap


def test_guards_stand_above_the_wave_rule_at_every_weight_and_leave_with_it(monkeypatch):
    guard_wave(monkeypatch, [OFFSET_GUARD, *MODE_GUARDS])
    start = converted(live(canary.rule(100)))
    for weight, snap in walk(start, "guard-test"):
        m = api(snap)
        assert wave_plan.current_weight(snap, "guard-test") == weight
        (g,) = urlmap.managed_guards(m, "apid wave guard-test")
        (r,) = [x for x in m["routeRules"] if x.get("description") == "apid wave guard-test"]
        assert g["priority"] < r["priority"] and g["service"] == canary.INCUMBENT and len(g["matchRules"]) == 3
        # Every request a guard selects stays on Python, even when it also matches the wave.
        for url, headers in ((POLL_URL + "&offset=20", ()), (POLL_URL + "&offset=0", ()),
                             (POLL_URL, (("X-Omi-Home-Page-Mode", "auto"),)), (POLL_URL, (("X-Omi-Home-Page-Mode", "indexed"),))):
            assert urlmap.resolve(m, "GET", url, headers) == {"service": canary.INCUMBENT}, (weight, url, headers)
        # Everything else the wave selects moves; a header value other than the guarded ones moves too.
        for headers in ((), (("X-Omi-Home-Page-Mode", "legacy"),)):
            assert urlmap.resolve(m, "GET", POLL_URL, headers) != {"service": canary.INCUMBENT}
        assert_tests_hold(snap)
        back = apply(snap, wave_plan.plan(snap, "guard-test", weight, 0))
        assert back["pathMatchers"] == start["pathMatchers"]  # the inverse removes rule and guards together
        assert wave_plan.dry_diff(snap, back)["problems"] == []


def test_a_weighted_wave_rule_without_its_guards_is_refused(monkeypatch):
    guard_wave(monkeypatch)
    snap = next(walk(converted(live()), "guard-test"))[1]
    m = api(snap)
    stripped = deepcopy(snap)
    api(stripped)["routeRules"] = [r for r in m["routeRules"] if not r.get("description", "").endswith(" guards")]
    with pytest.raises(ValueError, match="without all its guards"):
        wave_plan.current_weight(stripped, "guard-test")
    with pytest.raises(ValueError, match="without all its guards"):
        wave_plan.plan(stripped, "guard-test", 10, 100)
    assert any("without all its guards" in p for p in wave_plan.dry_diff(snap, stripped)["problems"])
    # Guards below the wave rule are not guards.
    below = deepcopy(snap)
    for r in api(below)["routeRules"]:
        if r.get("description", "").endswith(" guards"):
            r["priority"] = wave_plan.priority("guard-test") + 1
    with pytest.raises(ValueError, match="guards"):
        wave_plan.current_weight(below, "guard-test")
    # A drifted guard is refused, and so is another rule on the guard slot.
    drifted = deepcopy(snap)
    for r in api(drifted)["routeRules"]:
        if r.get("description", "").endswith(" guards"):
            r["matchRules"][0]["queryParameterMatches"][0] = {"name": "offset", "exactMatch": "5"}
    with pytest.raises(ValueError, match="differ from the reviewed guards"):
        wave_plan.current_weight(drifted, "guard-test")
    clash = converted(live())
    api(clash)["routeRules"].append({"priority": wave_plan.guard_priority("guard-test"), "matchRules": [{"fullPathMatch": "/x"}],
                                     "service": SYNC})
    with pytest.raises(ValueError, match="priority"):
        wave_plan.plan(clash, "guard-test", 0, 10)


def test_guards_at_weight_zero_are_not_live_rules_and_a_plan_clears_them(monkeypatch):
    guard_wave(monkeypatch)
    snap = next(walk(converted(live()), "guard-test"))[1]
    left = deepcopy(snap)  # the wave rule removed by hand, its guards left behind
    api(left)["routeRules"] = [r for r in api(snap)["routeRules"] if r.get("description") != "apid wave guard-test"]
    assert wave_plan.current_weight(left, "guard-test") == 0
    assert urlmap.managed_rules(api(left), "apid wave guard-test", {"/v1/guard-test"}) == []
    assert urlmap.managed_guards(api(apply(left, wave_plan.plan(left, "guard-test", 0, 0))), "apid wave guard-test") == []


def test_guards_take_no_regex_and_path_rules_refuse_them(monkeypatch):
    guard_wave(monkeypatch, [{**OFFSET_GUARD, "queryParameterMatches": [{"name": "offset", "regexMatch": "[1-9]"}]}])
    with pytest.raises(ValueError, match="exactMatch or presentMatch"):
        wave_plan.plan(converted(live()), "guard-test", 0, 10)
    guard_wave(monkeypatch)
    with pytest.raises(ValueError, match="cannot express"):
        wave_plan.plan(live(), "guard-test", 0, 10)


# The Home list as defined (not staged; lead, SCA-9191): GET /v1/conversations with offset exact 0,
# guarded so a request carrying X-Omi-Home-Page-Mode auto or indexed (Python's cutoff write,
# routers/conversations.py:1537-1541) stays on Python. It is not in waves.json until its owner
# closes cutoff_missing and query_invalid; README, Poll waves.
# Before staging HOME_LIST, mirror Python’s is_legacy_retention_sweep guard to prevent Windows cloud deletions (#30106).
HOME_LIST = {"routes": [{"unit": "conversations", "method": "GET", "pattern": "/v1/conversations",
                         "queryParameterMatches": [{"name": "offset", "exactMatch": "0"}]}],
             "guards": [{"method": "GET", "pattern": "/v1/conversations",
                         "headerMatches": [{"headerName": "X-Omi-Home-Page-Mode", "exactMatch": v}]} for v in ("auto", "indexed")]}


def test_the_home_list_definition_keeps_its_guarded_and_offset_pages_on_python(monkeypatch):
    monkeypatch.setitem(wave_plan.WAVES, "H1", {**deepcopy(wave_plan.wave("P2")), "name": "H1", **deepcopy(HOME_LIST)})
    CONTRACT_WAVES["H1"] = wave_plan.WAVES["H1"]  # plan it against a backend that meets its preconditions
    try:
        snap = converted(live(canary.rule(100)))
        st = wave_plan.stages(wave_plan.wave("H1"))
        for a, b in zip(st, st[1:]):
            snap = apply(snap, wave_plan.plan(snap, "H1", a, b))
    finally:
        del CONTRACT_WAVES["H1"]
    # P1's rule sits above H1's guards, which sit above H1's rule.
    assert wave_plan.priority("P1") < wave_plan.guard_priority("H1") < wave_plan.priority("H1")
    m = api(snap)
    apid, py = {"service": canary.TARGET}, {"service": canary.INCUMBENT}
    assert urlmap.resolve(m, "GET", "/v1/conversations?limit=25&offset=0") == apid
    for url, headers in (("/v1/conversations?limit=25&offset=0", (("X-Omi-Home-Page-Mode", "auto"),)),
                         ("/v1/conversations?limit=25&offset=0", (("X-Omi-Home-Page-Mode", "indexed"),)),
                         ("/v1/conversations?limit=25&offset=50", ()), ("/v1/conversations?limit=25", ())):
        assert urlmap.resolve(m, "GET", url, headers) == py, (url, headers)
    assert urlmap.resolve(m, "GET", "/v1/conversations?limit=25&offset=0", (("X-Omi-Home-Page-Mode", "legacy"),)) == apid


def test_status_poll_matches_only_get_on_lowercase_hex_go_handles():
    start = converted(live())
    snap = apply(start, wave_plan.plan(start, "status-poll", 0, 10))
    matcher = api(snap)
    rule = next(r for r in matcher["routeRules"] if r.get("description") == "apid wave status-poll")
    assert rule["matchRules"] == [{"regexMatch": "^/v2/sync-local-files/bp_go_[a-f0-9]+$",
                                   "headerMatches": [{"headerName": ":method", "exactMatch": "GET"}]}]
    base = "/v2/sync-local-files/"
    path = base + "bp_go_" + "0a" * 32
    for url in (path, path + "?surface_open=true", path[:-1], path + "0"):
        assert urlmap.resolve(matcher, "GET", url) == urlmap.target(rule)
    for method in ("HEAD", "DELETE", "POST", "OPTIONS"):
        assert urlmap.resolve(matcher, method, path) == {"service": canary.INCUMBENT}
    for url in (base + "bp_go_", path[:-1] + "A", path + "/release-hold",
                base + "bp_" + "0a" * 32, base + "bp_wh_x", base + "legacy", base + "held-audio"):
        assert urlmap.resolve(matcher, "GET", url) == {"service": canary.INCUMBENT}
    del rule["matchRules"][0]["headerMatches"]
    with pytest.raises(ValueError, match="reviewed form"):
        wave_plan.current_weight(snap, "status-poll")


def test_status_poll_refuses_a_regex_in_another_matcher():
    snap = converted(live())
    snap["pathMatchers"].append({"name": "other", "routeRules": [{"matchRules": [{"regexMatch": "^/other$"}]}]})
    with pytest.raises(ValueError, match="single regex slot"):
        wave_plan.plan(snap, "status-poll", 0, 10)


@pytest.mark.parametrize("poll_weight", [0, 10, 100])
def test_detail_and_poll_share_a_template_and_roll_back_independently(poll_weight):
    start = converted(live())
    if poll_weight:
        start = apply(start, wave_plan.plan(start, "P2", 0, 10))
    if poll_weight == 100:
        start = apply(start, wave_plan.plan(start, "P2", 10, 100))
    path = "/v1/conversations/abc"
    explicit = (("x-omi-recording-detail", "1"),)
    py = {"service": canary.INCUMBENT}
    poll = urlmap.resolve(api(start), "GET", path + "?status_poll=1")
    for weight, snap in walk(start, "D1"):
        m = api(snap)
        assert wave_plan.current_weight(snap, "P2") == poll_weight
        assert wave_plan.current_weight(snap, "D1") == weight
        assert "conversations" in wave_plan.routed_units(snap)
        target = urlmap.target(next(r for r in m["routeRules"] if r.get("description") == "apid wave D1"))
        assert urlmap.resolve(m, "GET", path + "?source=omi&include_discarded=1") == target
        assert urlmap.resolve(m, "GET", path, explicit) == py
        # The second hop of a read that Go handed over belongs to Python, a status poll's included.
        marker = (("x-omi-apid-fallback", "1"),)
        assert urlmap.resolve(m, "GET", path, marker) == py
        assert urlmap.resolve(m, "GET", path, (("X-Omi-Apid-Fallback", "0"),)) == target
        assert urlmap.resolve(m, "GET", path + "?status_poll=1", marker) == py
        guard = next(r for r in m["routeRules"] if r["description"] == "apid wave D1 guards")
        assert guard["priority"] == 195 and guard["service"] == canary.INCUMBENT
        assert urlmap.resolve(m, "GET", path) == target
        assert urlmap.resolve(m, "GET", path, (("X-Omi-Recording-Detail", "0"),)) == target
        assert urlmap.resolve(m, "GET", path + "?status_poll=1", explicit) == poll
        for suffix in ("count", "hidden-noise-counts", "live", "abc?status_poll=0", "abc?status_poll=",
                       "abc?include_translations=false", "abc?translation_cursor=", "abc?status_poll=1&translation_cursor=x"):
            assert urlmap.resolve(m, "GET", "/v1/conversations/" + suffix) == py
        assert apply(snap, wave_plan.plan(snap, "D1", weight, 0))["pathMatchers"] == start["pathMatchers"]
        without_poll = apply(snap, wave_plan.plan(snap, "P2", poll_weight, 0))
        assert wave_plan.current_weight(without_poll, "D1") == weight
        assert urlmap.resolve(api(without_poll), "GET", path + "?status_poll=1") == py
        broken = deepcopy(snap)
        api(broken)["routeRules"] = [r for r in api(broken)["routeRules"] if "before P2" not in r.get("description", "")]
        with pytest.raises(ValueError, match="before P2"):
            wave_plan.current_weight(broken, "D1")


def test_migration_keeps_sync_rule_and_only_splits_post():
    path = "/v1/users/migration/batch-requests"
    start = converted(live())
    snap = apply(start, wave_plan.plan(start, "user-migration", 0, 10))
    assert urlmap.resolve(api(snap), "POST", path) == {"routeAction": {"weightedBackendServices": [
        {"backendService": SYNC, "weight": 90}, {"backendService": canary.TARGET, "weight": 10}]}}
    assert wave_plan.routed_units(snap) == {"user-migration"}
    for method in set(urlmap.METHODS) - {"POST"}:
        assert urlmap.resolve(api(snap), method, path) == {"service": SYNC}
    assert urlmap.resolve(api(snap), "POST", "/v1/sync-local-files") == {"service": SYNC}
    assert api(apply(snap, wave_plan.plan(snap, "user-migration", 10, 0))) == api(start)
    original = next(r for r in api(start)["routeRules"] if {"fullPathMatch": path} in r["matchRules"])
    original["priority"] = 2
    with pytest.raises(ValueError, match="shadowed"):
        wave_plan.plan(start, "user-migration", 0, 10)
    api(start)["routeRules"].remove(original)
    with pytest.raises(ValueError, match="fall through"):
        wave_plan.plan(start, "user-migration", 0, 10)


def test_wave_2e_preserves_2b_rollback_and_guard_with_all_earlier_waves_at_100():
    snap = converted(live())
    earlier = NAMES[:NAMES.index("2E")]
    for name in earlier:
        st = wave_plan.stages(wave_plan.wave(name))
        for frm, to in zip(st, st[1:]):
            snap = apply(snap, wave_plan.plan(snap, name, frm, to))
    for weight in (10, 100):
        prev = 0 if weight == 10 else 10
        snap = apply(snap, wave_plan.plan(snap, "2E", prev, weight))
        assert wave_plan.current_weight(snap, "2E") == weight
        rolled = apply(snap, wave_plan.plan(snap, "2B", 100, 0))
        assert wave_plan.current_weight(rolled, "2B") == 0
        assert wave_plan.current_weight(rolled, "2E") == weight
        for path in ("/v1/goals/all", "/v1/candidates/control",
                     "/v1/announcements/all", "/v1/announcements/changelogs",
                     "/v1/announcements/features", "/v1/announcements/general"):
            assert urlmap.resolve(api(rolled), "GET", path) == {"service": canary.INCUMBENT}


def _concrete(r):
    """A request the contract route or guard `r` selects: templates filled, predicates satisfied."""
    path = re.sub(r"\{[^}]+\}", "bp_go_" + "a" * 64, r["pattern"])
    query = "&".join(f'{q["name"]}={q.get("exactMatch", "1")}' for q in r.get("queryParameterMatches", []))
    headers = tuple((h["headerName"], h["exactMatch"]) for h in r.get("headerMatches", []))
    return r["method"], path + ("?" + query if query else ""), headers


def test_d1_rolls_back_independently_and_captures_no_earlier_wave_with_all_earlier_waves_at_100():
    earlier = NAMES[:NAMES.index("D1")]
    assert "2E" in earlier and "2B" in earlier
    base = converted(live())
    for name in earlier:
        st = wave_plan.stages(wave_plan.wave(name))
        for frm, to in zip(st, st[1:]):
            base = apply(base, wave_plan.plan(base, name, frm, to))
    requests = [_concrete(r) for n in earlier for r in (*wave_plan.wave(n)["routes"], *wave_plan.wave(n).get("guards", []))]
    fallback_2b = ("/v1/goals/all", "/v1/candidates/control", "/v1/announcements/all",
                   "/v1/announcements/changelogs", "/v1/announcements/features", "/v1/announcements/general")
    snap = base
    for weight, snap in walk(base, "D1"):
        assert wave_plan.current_weight(snap, "D1") == weight
        for name in earlier:
            top = wave_plan.stages(wave_plan.wave(name))[-1]
            assert wave_plan.current_weight(snap, name) == top
            rolled = apply(snap, wave_plan.plan(snap, name, top, 0))
            base_rolled = apply(base, wave_plan.plan(base, name, top, 0))
            assert wave_plan.current_weight(rolled, name) == 0
            assert wave_plan.current_weight(rolled, "D1") == weight
            # Zero template capture: D1 changes no earlier wave's request, live or rolled back.
            for method, url, headers in requests:
                assert urlmap.resolve(api(snap), method, url, headers) == urlmap.resolve(api(base), method, url, headers), (weight, url)
                assert urlmap.resolve(api(rolled), method, url, headers) == urlmap.resolve(api(base_rolled), method, url, headers), (weight, name, url)
            if name == "2B":
                for path in fallback_2b:
                    assert urlmap.resolve(api(rolled), "GET", path) == {"service": canary.INCUMBENT}
            # And rolling D1 back afterwards restores that wave's rolled-back map exactly.
            assert apply(rolled, wave_plan.plan(rolled, "D1", weight, 0))["pathMatchers"] == base_rolled["pathMatchers"]
    assert apply(snap, wave_plan.plan(snap, "D1", 100, 0))["pathMatchers"] == base["pathMatchers"]


def test_sync_upload_guards_and_rollback():
    name, path = "sync-upload", "/v2/sync-local-files"
    start, manifest = converted(live()), upload_manifest()
    assert wave_plan.current_weight(start, name) == 0
    with pytest.raises(ValueError, match="upload manifest"):
        wave_plan.plan(start, name, 0, 10)
    snap = apply(start, wave_plan.plan(start, name, 0, 10, apid_manifest=manifest))
    matcher = api(snap)
    guard, = urlmap.managed_guards(matcher, "apid wave sync-upload")
    rule, = [r for r in matcher["routeRules"] if r.get("description") == "apid wave sync-upload"]
    assert (guard["priority"], rule["priority"]) == (205, 210)
    assert guard["service"] == SYNC
    assert urlmap.resolve(matcher, "POST", path) == {"routeAction": {"weightedBackendServices": [
        {"backendService": SYNC, "weight": 90}, {"backendService": canary.TARGET, "weight": 10}]}}
    for method in set(urlmap.METHODS) - {"POST"}:
        assert urlmap.resolve(matcher, method, path) == {"service": SYNC}
    for query in ("conversation_id", "recording_session_id", "repair_job_id", "end_id"):
        assert urlmap.resolve(matcher, "POST", f"{path}?{query}=x") == {"service": SYNC}
    for header in ("X-Omi-Phone-First", "X-BYOK-OpenAI", "X-Omi-Capture-Evidence", "X-Omi-Upload-Journal-Recovery"):
        assert urlmap.resolve(matcher, "POST", path, ((header, "x"),)) == {"service": SYNC}
    allow = wave_plan.manifest_allowlist(manifest)
    assert wave_plan.guard(snap, allow, manifest)["routed"] == ["synchttp-upload"]
    for key in ("POST /v2/sync-local-files", "GO_BATCH_SESSION_NAMESPACE", "GO_BATCH_SESSION_UID_ALLOWLIST", "640MiB"):
        with pytest.raises(ValueError, match="sync upload"):
            wave_plan.guard(snap, allow, manifest.replace(key, "wrong"))
    assert api(apply(snap, wave_plan.plan(snap, name, 10, 0))) == api(start)

def test_mcp_hosted_keeps_tool_posts_issuance_and_explicit_waits_on_python():
    start = converted(live())
    assert wave_plan.current_weight(start, "mcp-hosted") == 0
    snap = apply(start, wave_plan.plan(start, "mcp-hosted", 0, 10))
    m = api(snap)
    for path in ("/v1/mcp", "/v1/mcp/sse", "/v1/mcp/"):
        assert urlmap.resolve(m, "POST", path) == {"service": INTEGRATION}
    for path in ("/token", "/authorize"):
        assert urlmap.resolve(m, "POST", path) == {"service": canary.INCUMBENT}
    for query in ("wait_seconds=50", "after=1-0&wait_seconds=20", "wait_seconds=1&wait_seconds=50"):
        assert urlmap.resolve(m, "GET", "/v1/mcp/chat/wait?" + query) == {"service": INTEGRATION}
    assert urlmap.resolve(m, "GET", "/v1/mcp/chat/wait?after=1-0") != {"service": INTEGRATION}
    assert apply(snap, wave_plan.plan(snap, "mcp-hosted", 10, 0))["pathMatchers"] == start["pathMatchers"]


def test_held_manifest_only_moves_exact_get_and_rolls_back_independently():
    start = converted(live())
    name = "held-manifest"
    path = "/v2/sync-local-files/held-audio"
    poll = "/v2/sync-local-files/bp_go_" + "a" * 64
    assert wave_plan.current_weight(start, name) == 0
    active = apply(start, wave_plan.plan(start, "status-poll", 0, 10))
    both = apply(active, wave_plan.plan(active, name, 0, 10))
    assert wave_plan.current_weight(both, name) == 10
    assert wave_plan.current_weight(both, "status-poll") == 10
    assert urlmap.resolve(api(active), "GET", path) == {"service": canary.INCUMBENT}
    for query in ("", "?limit=50&cursor=7.0%3Aa"):
        assert urlmap.resolve(api(both), "GET", path + query) != {"service": canary.INCUMBENT}
    for other in (path + "/", path + "/segment/audio", path + "/commit", poll, "/v2/sync-local-files/legacy"):
        for method in ("GET", "POST"):
            assert urlmap.resolve(api(both), method, other) == urlmap.resolve(api(active), method, other)
    for method in ("POST", "DELETE", "HEAD", "OPTIONS", "PATCH"):
        assert urlmap.resolve(api(both), method, path) == {"service": canary.INCUMBENT}
    assert apply(both, wave_plan.plan(both, name, 10, 0))["pathMatchers"] == active["pathMatchers"]
    alone = apply(both, wave_plan.plan(both, "status-poll", 10, 0))
    assert wave_plan.current_weight(alone, name) == 10
    assert urlmap.resolve(api(alone), "GET", poll) == {"service": canary.INCUMBENT}
    assert apply(alone, wave_plan.plan(alone, name, 10, 0))["pathMatchers"] == start["pathMatchers"]


def test_mcp_read_post_routes_plain_and_annotated_calls_and_rolls_back_independently():
    start = converted(live())
    name = "mcp-read-post"
    assert wave_plan.current_weight(start, name) == 0
    wave = wave_plan.wave(name)
    assert len(wave["routes"]) == 2
    assert any(e["name"] == e["key"] == "MEMORY_V3_CURSOR_SECRET" for e in wave["secretEnv"])
    probes = apply(start, wave_plan.plan(start, "mcp-hosted", 0, 10))
    for seconds in (None, 30, 129):
        with pytest.raises(ValueError, match="--apid-timeout-seconds"):
            wave_plan.plan(probes, name, 0, 10, apid_timeout_seconds=seconds)
    snap = apply(probes, wave_plan.plan(probes, name, 0, 10, apid_timeout_seconds=130))
    with pytest.raises(ValueError, match="--apid-timeout-seconds"):
        wave_plan.plan(snap, name, 10, 100)
    assert wave_plan.current_weight(snap, name) == 10
    assert wave_plan.current_weight(snap, "mcp-hosted") == 10
    for path in ("/v1/mcp", "/v1/mcp/sse"):
        for headers in ((), (("Mcp-Method", "tools/list"),),
                        (("Mcp-Method", "tools/call"), ("Mcp-Name", "create_memory")),
                        (("Mcp-Method", "tools/call"), ("Mcp-Name", "get_conversations"))):
            assert urlmap.resolve(api(start), "POST", path, headers) == {"service": INTEGRATION}
            assert urlmap.resolve(api(snap), "POST", path, headers) != {"service": INTEGRATION}
        for method in ("GET", "HEAD", "OPTIONS", "DELETE", "PATCH"):
            assert urlmap.resolve(api(snap), method, path) == urlmap.resolve(api(probes), method, path)
    assert urlmap.resolve(api(snap), "POST", "/v1/mcp/") == {"service": INTEGRATION}
    assert apply(snap, wave_plan.plan(snap, name, 10, 0))["pathMatchers"] == probes["pathMatchers"]
    post_only = apply(snap, wave_plan.plan(snap, "mcp-hosted", 10, 0))
    assert wave_plan.current_weight(post_only, name) == 10


def test_developer_cards_budget_blocks_only_forward_plans(monkeypatch):
    name = "developer-cards"
    start, manifest = converted(live()), upload_manifest(name)
    with pytest.raises(ValueError, match="blocked route: developer-cards: Firestore read budget"):
        wave_plan.plan(start, name, 0, 10, apid_manifest=manifest)
    with monkeypatch.context() as allowed:
        allowed.delitem(wave_plan.CONTRACT["routePreconditions"][name], "blocked")
        active = apply(start, wave_plan.plan(start, name, 0, 10, apid_manifest=manifest))
    assert apply(active, wave_plan.plan(active, name, 10, 0))["pathMatchers"] == start["pathMatchers"]


def test_developer_cards_get_only_keeps_all_full_reader_queries_and_writes_on_python(cards_budget_accepted):
    name, path = "developer-cards", "/v1/dev/user/conversations"
    start, manifest = converted(live()), upload_manifest(name)
    assert wave_plan.current_weight(start, name) == 0
    with pytest.raises(ValueError, match="GET stamp route"):
        wave_plan.plan(start, name, 0, 10, apid_manifest=upload_manifest())
    active = apply(start, wave_plan.plan(start, "sync-upload", 0, 10, apid_manifest=manifest))
    both = apply(active, wave_plan.plan(active, name, 0, 10, apid_manifest=manifest))
    assert wave_plan.current_weight(both, name) == 10
    assert wave_plan.current_weight(both, "sync-upload") == 10
    matcher = api(both)
    incumbent = {"service": canary.INCUMBENT}
    for query in ("", "?cursor=token&limit=25", "?start_date=2026-12-01&categories=work"):
        assert urlmap.resolve(matcher, "GET", path + query) != incumbent
    for key in ("include_transcript", "folder_id", "starred", "offset"):
        for value in ("", "false", "true", "0", "1"):
            assert urlmap.resolve(matcher, "GET", f"{path}?limit=5&{key}={value}") == incumbent
    for method in set(urlmap.METHODS) - {"GET"}:
        assert urlmap.resolve(matcher, method, path) == incumbent
    for suffix in ("/", "/id", "/search", "/from-segments"):
        for method in ("GET", "POST", "PATCH", "DELETE"):
            assert urlmap.resolve(matcher, method, path + suffix) == incumbent
    allow = wave_plan.manifest_allowlist(manifest)
    assert "developer-cards" in wave_plan.guard(both, allow, manifest)["routed"]
    with pytest.raises(ValueError, match="writable route"):
        wave_plan.guard(both, allow, manifest.replace("GET " + path, "POST " + path))
    assert apply(both, wave_plan.plan(both, name, 10, 0))["pathMatchers"] == active["pathMatchers"]
    alone = apply(both, wave_plan.plan(both, "sync-upload", 10, 0))
    assert wave_plan.current_weight(alone, name) == 10
    assert apply(alone, wave_plan.plan(alone, name, 10, 0))["pathMatchers"] == start["pathMatchers"]
