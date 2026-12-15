"""Run with pytest from backend-go.

api.omi.me on method-aware route rules (ruling 2026-12-14T23:12Z): conversion, the offline
dry diff, and canary.py / wave_plan.py in both matcher modes.
"""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import canary  # noqa: E402
import urlmap  # noqa: E402
import wave_plan  # noqa: E402

ROOT = canary.ROOT
SYNC, LISTEN, INTEGRATION = ROOT + "backend-sync-be", ROOT + "backend-listen-be", ROOT + "integration-be"
NAMES = list(wave_plan.WAVES)



# Production backend-p7011d70-43692 and backend-p7233630-41874 at ro-prod 2026-12-15T14:12Z:
# CALLS_RECAP_MODE=off, REVIEW_SURFACE_MODE=on, OPEN_LOOPS_ENABLED unset. Walks and stage tests
# plan 2C (review preconditions) against it.
OPEN_LOOPS_BACKEND = {"backend-prod-00001": [{"name": "CALLS_RECAP_MODE", "value": "off"},
                                             {"name": "REVIEW_SURFACE_MODE", "value": "on"}]}


@pytest.fixture(autouse=True)
def open_loops_backend(monkeypatch):
    real = wave_plan.backend_drift

    def drift(w, backend_env):
        names = set(wave_plan.backend_env_names(w))
        if backend_env is None and names and names <= {"CALLS_RECAP_MODE", "OPEN_LOOPS_ENABLED", "REVIEW_SURFACE_MODE"}:
            backend_env = OPEN_LOOPS_BACKEND
        return real(w, backend_env)
    monkeypatch.setattr(wave_plan, "backend_drift", drift)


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
    {"prefixMatch": "/a/", "headerMatches": [{"headerName": "x-env", "exactMatch": "beta"}]},
    {"prefixMatch": "/a/", "queryParameterMatches": [{"name": "q", "presentMatch": True}]},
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


@pytest.mark.parametrize("name", NAMES)
def test_each_wave_walks_on_route_rules_with_one_match_rule_per_method(name):
    start = converted(live(canary.rule(100)))
    snap = start
    st = wave_plan.stages(wave_plan.wave(name))  # receipts-wait has its own stages
    for before, after in zip(st, st[1:]):
        snap = apply(snap, wave_plan.plan(snap, name, before, after))
        assert wave_plan.current_weight(snap, name) == after
        assert apply(snap, wave_plan.plan(snap, name, after, 0))["pathMatchers"] == start["pathMatchers"]
    w = wave_plan.wave(name)
    (rule,) = [r for r in api(snap)["routeRules"] if r.get("description") == f"apid wave {name}"]
    assert len(rule["matchRules"]) == len(w["routes"])
    m = api(snap)
    for r in w["routes"]:
        probe = urlmap.sample(wave_plan.url_path(r))
        assert urlmap.resolve(m, r["method"], probe) == {"service": canary.TARGET}
        own = {x["method"] for x in w["routes"] if wave_plan.url_path(x) == wave_plan.url_path(r)}
        for method in {"POST", "PATCH", "DELETE", "OPTIONS"} - own:  # 2D and receipts-wait move POSTs
            assert urlmap.resolve(m, method, probe) == {"service": canary.INCUMBENT}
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
    with pytest.raises(ValueError, match="cannot express"):
        wave_plan.current_weight(live(), "2A")


def test_guard_reads_route_rules():
    snap = converted(live(canary.rule(100)))
    snap = apply(snap, wave_plan.plan(snap, "2B", 0, 10))
    assert "action-items" in wave_plan.guard(snap, wave_plan.wave("2B")["allowlist"])["routed"]
    with pytest.raises(ValueError, match="would drop"):
        wave_plan.guard(snap, wave_plan.wave("2A")["allowlist"])
    api(snap)["routeRules"].append({"priority": 7, "matchRules": [{"fullPathMatch": "/v1/rogue"}], "service": canary.TARGET})
    with pytest.raises(ValueError, match="outside every reviewed stage"):
        wave_plan.guard(snap, wave_plan.wave("2C")["allowlist"])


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


def test_restore_drops_the_tests_key_when_none_remain():
    saved = live()
    assert "tests" not in wave_plan.restore(saved, converted(saved))


# --- Plans keep the map's tests true (Google rejects an update whose tests fail) -----------------

def assert_tests_hold(snap):
    m = api(snap)
    assert urlmap.test_failures("api.omi.me", m, snap.get("tests", [])) == []
    assert [t for t in snap["tests"] if t["host"] == "api.omi.me"] == urlmap.tests("api.omi.me", m)


def test_every_stage_and_inverse_keeps_every_test_true():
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
            snap = apply(snap, wave_plan.plan(snap, name, before, after))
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
