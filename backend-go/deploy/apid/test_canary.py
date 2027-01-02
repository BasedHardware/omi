"""Run with pytest from backend-go. Requires Helm and PyYAML.

The update-policy canary: dark by default, one GET route, one-stage steps, instant inverse.
"""

from copy import deepcopy
import json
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
def nothing_graduated(monkeypatch):
    """Plans below walk the canary's stage mechanics; the graduated tests restore the marker."""
    monkeypatch.setitem(canary.CONTRACT, "graduated", False)

DIGEST = "sha256:" + "a" * 64
REVISION = "a" * 40
ENABLED = [
    "--set", f"replicaCount=2,image.repository=example.invalid/apid,image.digest={DIGEST}",
    "--set", "canary.enabled=true,canary.negName=prod-apid-neg,canary.serviceAccountName=apid",
    "--set", "canary.firestoreProject=based-hardware,canary.firestoreDatabase=omi-uc1",
    "--set", "canary.flagsFirestoreProject=based-hardware,canary.flagsFirestoreDatabase=omi-flags",
    # The backend's existing Redis, wired as the other prod-omi-backend pods wire it.
    "--set", "redisHostConfigMap.name=prod-omi-backend-config,redisPasswordSecret.name=prod-omi-backend-secrets",
    "--set-string", "redisPort=13151",
]
REDIS_HOST = {"configMapKeyRef": {"name": "prod-omi-backend-config", "key": "REDIS_DB_HOST"}}
REDIS_PASSWORD = {"secretKeyRef": {"name": "prod-omi-backend-secrets", "key": "REDIS_DB_PASSWORD"}}


def env_of(objects):
    (container,) = objects["Deployment"]["spec"]["template"]["spec"]["containers"]
    return {v["name"]: v.get("value", v.get("valueFrom")) for v in container["env"]}


def render(*options):
    data = subprocess.check_output(["helm", "template", "dark", HERE, *options])
    return {o["kind"]: o for o in yaml.safe_load_all(data) if o}


def refuses(*options):
    return subprocess.run(["helm", "template", "dark", HERE, *options], capture_output=True).returncode != 0


def test_default_is_dark_at_weight_zero():
    subprocess.run(["helm", "lint", HERE], check=True)
    values = yaml.safe_load((HERE / "values.yaml").read_text())["canary"]
    assert values["enabled"] is False and values["weight"] == 0
    assert values["method"] == "GET" and values["path"] == canary.PATH
    objects = render()
    assert set(objects) == {"Deployment", "Service"}
    assert "selector" not in objects["Service"]["spec"] and "annotations" not in objects["Service"]["metadata"]
    args = objects["Deployment"]["spec"]["template"]["spec"]["containers"][0]["args"]
    assert "--listen=127.0.0.1:8080" in args and "--allowlist=desktop" in args
    # Scaling up alone still publishes nothing.
    scaled = render("--set", f"replicaCount=2,image.digest={DIGEST}")
    assert "selector" not in scaled["Service"]["spec"] and "ConfigMap" not in scaled


@pytest.mark.parametrize("weight", [0, 1, 10, 50, 100])
def test_enabled_publishes_only_the_neg_and_declares_the_stage(weight):
    objects = render(*ENABLED, "--set", f"canary.weight={weight}")
    assert set(objects) == {"Deployment", "Service", "PodDisruptionBudget", "ConfigMap"}
    service = objects["Service"]
    assert service["spec"]["type"] == "ClusterIP"
    assert service["spec"]["selector"] == objects["Deployment"]["spec"]["selector"]["matchLabels"]
    assert json.loads(service["metadata"]["annotations"]["cloud.google.com/neg"]) == {
        "exposed_ports": {"8080": {"name": "prod-apid-neg"}}
    }
    pod = objects["Deployment"]["spec"]["template"]["spec"]
    (container,) = pod["containers"]
    assert container["args"] == [
        "--mode=read-only", "--allowlist=desktop,updates", "--listen=0.0.0.0:8080", "--ops-listen=127.0.0.1:9090",
    ]  # boost 1 is apid's default: no flag, so an image older than --rate-limit-boost still starts
    assert pod["serviceAccountName"] == "apid" and pod["automountServiceAccountToken"] is False
    assert env_of(objects) == {
        "GO_RECORDING_STATE_READS": "false", "GO_OWNER_RETRY": "false",
        "GOMEMLIMIT": "640MiB", "OMI_ENV_STAGE": "dev", "REDIS_DB_HOST": REDIS_HOST, "REDIS_DB_PORT": "13151",
        "REDIS_DB_PASSWORD": REDIS_PASSWORD,
        "FIRESTORE_PROJECT": "based-hardware", "FIRESTORE_DATABASE_ID": "omi-uc1",
        # The maintenance_notice overlay reads the flag store; without it the body loses parity.
        "OMI_FLAGS_FIRESTORE_PROJECT": "based-hardware", "OMI_FLAGS_FIRESTORE_DATABASE": "omi-flags",
    }
    route = json.loads(objects["ConfigMap"]["data"]["route.json"])
    assert route == {"method": "GET", "path": canary.PATH, "weight": weight, "neg": "prod-apid-neg",
                     "revision": REVISION, "inverse": {"weight": 0}}


@pytest.mark.parametrize("option", [
    "canary.weight=1",  # positive weight while disabled
    "canary.weight=5", "canary.weight=-1", "canary.weight=101", "canary.weight=1.5",
    "canary.method=POST", "canary.method=HEAD", "canary.method=get",
    "canary.path=/v2/desktop/update-policy/", "canary.path=/v2/desktop/*",
    "canary.enabled=yes", "trafficEnabled=true",
])
def test_refuses_invalid_route_or_weight(option):
    assert refuses("--set", option)
    if option.startswith(("canary.weight=5", "canary.weight=-", "canary.weight=101", "canary.weight=1.5", "canary.method", "canary.path")):
        assert refuses(*ENABLED, "--set", option)


@pytest.mark.parametrize("option", [
    "replicaCount=1", "canary.negName=", "canary.negName=Bad_Name", "canary.serviceAccountName=", "canary.firestoreProject=",
    "canary.firestoreDatabase=", "canary.flagsFirestoreProject=", "canary.flagsFirestoreDatabase=",
])
def test_enabled_canary_requires_every_prerequisite(option):
    assert refuses(*ENABLED, "--set", option)
    assert refuses(*ENABLED, "--set-string", "canary.weight=1")


def test_enabled_canary_refuses_the_dark_redis_placeholder():
    # Without a Redis source the pods would point at a redis-dark that does not exist.
    unwired = ["--set", "redisHostConfigMap.name=,redisPasswordSecret.name=", "--set-string", "redisPort=6379"]
    assert refuses(*ENABLED, *unwired)
    # An explicit host is accepted; the password stays unset without a Secret.
    env = env_of(render(*ENABLED, *unwired, "--set", "redisHost=redis.internal"))
    assert env["REDIS_DB_HOST"] == "redis.internal" and env["REDIS_DB_PORT"] == "6379" and "REDIS_DB_PASSWORD" not in env


@pytest.mark.parametrize("option", [
    "redisPort=", "redisPort=0", "redisPort=63a9", "redisPort=65536", "redisHostConfigMap.key=", "redisPasswordSecret.key=",
])
def test_refuses_malformed_redis_wiring(option):
    assert refuses(*ENABLED, "--set-string", option)


def test_dark_chart_can_use_the_shared_redis_without_the_canary():
    env = env_of(render("--set", "redisHostConfigMap.name=prod-omi-backend-config,redisPasswordSecret.name=prod-omi-backend-secrets",
                        "--set", "redisPort=13151"))
    assert env == {"GOMEMLIMIT": "640MiB", "OMI_ENV_STAGE": "dev", "REDIS_DB_HOST": REDIS_HOST, "REDIS_DB_PORT": "13151", "REDIS_DB_PASSWORD": REDIS_PASSWORD}


def test_enabled_canary_requires_a_pinned_digest():
    assert refuses("--set", "replicaCount=2,canary.enabled=true,canary.negName=n,canary.serviceAccountName=a,canary.firestoreProject=p")



# --- Prod values (gcp_backend.yml mode=apid-install) -----------------------------------------

PROD = ["-f", str(HERE / "values-prod.yaml")]
# The install pins these after values-prod.yaml; the release can never admit traffic.
INSTALL = [*PROD, "--set-string", f"image.digest={DIGEST}", "--set", "canary.weight=0", "--set", "trafficEnabled=false"]


def test_pod_monitoring_scrapes_the_ops_port_from_the_pod():
    objects = render(*ENABLED, "--set", "podMonitoring.enabled=true")
    (container,) = objects["Deployment"]["spec"]["template"]["spec"]["containers"]
    assert "--ops-listen=0.0.0.0:9090" in container["args"]
    assert {"name": "ops", "containerPort": 9090} in container["ports"]
    # The Service publishes only the API port; the ops port is reachable only from the pod address.
    assert objects["Service"]["spec"]["ports"] == [{"name": "http", "port": 8080, "targetPort": 8080}]
    monitor = objects["PodMonitoring"]
    assert monitor["apiVersion"] == "monitoring.googleapis.com/v1" and monitor["metadata"]["name"] == "dark"
    assert monitor["spec"] == {
        "targetLabels": {"fromPod": [{"from": "service_name", "to": "service_name"},
                                     {"from": "omi_image_revision", "to": "revision"}]},
        "selector": {"matchLabels": objects["Deployment"]["spec"]["selector"]["matchLabels"]},
        "endpoints": [{"port": "ops", "path": "/metrics", "interval": "15s"}],
    }
    assert refuses(*ENABLED, "--set-string", "podMonitoring.enabled=true")


def test_prod_values_render_the_weight_zero_release():
    subprocess.run(["helm", "lint", HERE, *INSTALL], check=True)
    objects = render(*INSTALL)
    assert set(objects) == {"Deployment", "Service", "PodDisruptionBudget", "ConfigMap", "PodMonitoring"}
    deployment = objects["Deployment"]
    pod = deployment["spec"]["template"]["spec"]
    (container,) = pod["containers"]
    assert deployment["spec"]["replicas"] == 6
    assert container["image"] == f"gcr.io/based-hardware/apid@{DIGEST}"
    assert pod["serviceAccountName"] == "prod-omi-apid"
    assert container["resources"] == {"requests": {"cpu": "250m", "memory": "256Mi"}, "limits": {"cpu": "1", "memory": "1Gi"}}
    # Python's limits are base x RATE_LIMIT_BOOST (100 on the prod backend); apid applies the same.
    assert "--rate-limit-boost=100" in container["args"]
    assert env_of(objects) == {
        "GO_RECORDING_STATE_READS": "false", "GO_OWNER_RETRY": "false",
        "GOMEMLIMIT": "640MiB", "OMI_ENV_STAGE": "prod", "REDIS_DB_HOST": REDIS_HOST, "REDIS_DB_PORT": "13151", "REDIS_DB_PASSWORD": REDIS_PASSWORD,
        "FIRESTORE_PROJECT": "based-hardware", "FIRESTORE_DATABASE_ID": "omi-uc1",
        "OMI_FLAGS_FIRESTORE_PROJECT": "based-hardware", "OMI_FLAGS_FIRESTORE_DATABASE": "omi-flags",
        "TYPESENSE_HOST": {"configMapKeyRef": {"name": "prod-omi-backend-config", "key": "TYPESENSE_HOST"}},
        "TYPESENSE_API_KEY": {"secretKeyRef": {"name": "prod-omi-backend-secrets", "key": "TYPESENSE_API_KEY"}},
        # Keep the secret references fixed and match all literals through the loaded developer-cards wave.
        **{name: {"secretKeyRef": {"name": "prod-omi-backend-secrets", "key": name}}
           for name in ("GITHUB_TOKEN", "ADMIN_KEY", "GOOGLE_MAPS_API_KEY", "ENCRYPTION_SECRET", "GO_BATCH_SESSION_UID_ALLOWLIST", "MEMORY_V3_CURSOR_SECRET")},
        **{e["name"]: e["value"] for e in wave_plan.wave("developer-cards")["env"]},
    }
    # Rolls under live traffic: a new pod is Ready before an old one stops, and one always stays.
    assert deployment["spec"]["strategy"] == {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}}
    assert objects["PodDisruptionBudget"]["spec"]["maxUnavailable"] == 1
    assert json.loads(objects["Service"]["metadata"]["annotations"]["cloud.google.com/neg"]) == {
        "exposed_ports": {"8080": {"name": "prod-apid-neg"}}
    }
    route = json.loads(objects["ConfigMap"]["data"]["route.json"])
    assert route["weight"] == 0 and route["neg"] == "prod-apid-neg" and route["revision"] == REVISION


@pytest.mark.parametrize("boost", ["0", "-1", "null"])
def test_chart_refuses_a_missing_or_non_positive_rate_limit_boost(boost):
    assert refuses(*INSTALL, "--set", f"rateLimitBoost={boost}")
    assert refuses(*INSTALL, "--set-string", "rateLimitBoost=100")  # a string is not the typed boost


def test_chart_refuses_a_boost_above_apids_ceiling(tmp_path):
    # Python has no ceiling; apid refuses above 1e6 so no limit overflows int64. Fail at render.
    for boost, refused in (("1.0e17", True), ("1000001", True), ("1000000", False)):
        values = tmp_path / "boost.yaml"
        values.write_text(f"rateLimitBoost: {boost}\n")
        assert refuses(*INSTALL, "-f", str(values)) is refused, boost


def test_prod_values_refuse_a_missing_digest_or_traffic():
    assert refuses(*PROD)  # positive replicas without a pinned digest
    assert refuses(*INSTALL, "--set", "trafficEnabled=true")
    assert refuses(*INSTALL, "--set-string", "image.digest=sha256:short")


def test_apid_install_pins_weight_zero_after_prod_values():
    workflow = (HERE.parents[2] / ".github/workflows/gcp_backend.yml").read_text()
    job = workflow.split("\n  apid-helm:\n", 1)[1].split("\n  # Plan B B2", 1)[0]
    install = job.split("- name: Install chart at weight 0", 1)[1].split("- name:", 1)[0]
    assert '-f "$CHART/values-prod.yaml"' in install
    assert install.index("values-prod.yaml") < install.index("--set canary.weight=0 --set trafficEnabled=false")
    assert "--rollback-on-failure --wait --timeout 5m" in install
    replicas = render(*INSTALL)["Deployment"]["spec"]["replicas"]
    assert f'assert docs["Deployment"]["spec"]["replicas"] == {replicas},' in job
    assert f'[[ "$ready" == {replicas}/{replicas} ]]' in job
    assert "RELEASE: prod-omi-apid" in job and "NAMESPACE: prod-omi-backend" in job


def test_apid_install_and_rollback_guard_use_candidate_route_dumps():
    workflow = yaml.safe_load((HERE.parents[2] / ".github/workflows/gcp_backend.yml").read_text())
    steps = workflow["jobs"]["apid-helm"]["steps"]
    guard, = [s for s in steps if s.get("name") == "Refuse a release that would drop a routed unit"]
    assert "if" not in guard
    script = guard["run"]
    assert script.index('get manifest "$RELEASE" --revision') < script.index('apid_image="$(python3 - "$RUNNER_TEMP/apid.yaml"')
    assert '--entrypoint /apid "$apid_image" --dump-routes --mode=all > "$RUNNER_TEMP/go.json"' in script
    assert 'OMI_ROLE=all backend/scripts/openapi_runner.sh "$GITHUB_WORKSPACE/backend-go/tools/routeburndown/python_routes.py" > "$RUNNER_TEMP/python.json"' in script
    command = script.split('wave_plan.py" guard ', 1)[1].split(')"', 1)[0]
    assert '--apid "$RUNNER_TEMP/go.json" --python "$RUNNER_TEMP/python.json"' in command


# --- URL-map plan ----------------------------------------------------------------------------

def snapshot(*rules, default=canary.INCUMBENT):
    other = {"paths": ["/v2/sync-local-files"], "service": canary.ROOT + "sync-be"}
    return {
        "name": "custom-domains-49a4", "fingerprint": "fp",
        "hostRules": [{"hosts": ["api.omi.me"], "pathMatcher": "api"}],
        "pathMatchers": [{"name": "api", "defaultService": default, "pathRules": [other, *rules]}],
    }


def apply(snap, patch):
    return {**snap, "pathMatchers": patch["pathMatchers"]}


def test_plan_walks_every_stage_and_back_to_zero():
    live = snapshot()
    assert canary.current_weight(live) == 0
    for before, after in zip(canary.STAGES, canary.STAGES[1:]):
        patch = canary.plan(live, before, after)
        assert patch["fingerprint"] == "fp"
        live = apply(live, patch)
        assert canary.current_weight(live) == after
        # The inverse is available from every stage and restores the original map exactly.
        assert apply(live, canary.plan(live, after, 0)) == snapshot()
    assert live["pathMatchers"][0]["pathRules"][-1] == {"paths": [canary.PATH], "service": canary.TARGET}


def test_weighted_rule_splits_between_incumbent_and_apid():
    weights = canary.rule(10)["routeAction"]["weightedBackendServices"]
    assert weights == [{"backendService": canary.INCUMBENT, "weight": 90}, {"backendService": canary.TARGET, "weight": 10}]


@pytest.mark.parametrize(("start", "frm", "to"), [
    (0, 0, 10), (0, 0, 100), (1, 1, 50),  # skipping a stage
    (10, 10, 1),  # backward but not to the inverse
    (0, 1, 10),  # live stage differs from the declared one
    (0, 0, 5),
])
def test_plan_refuses_unreviewed_moves(start, frm, to):
    live = snapshot(canary.rule(start)) if start else snapshot()
    with pytest.raises(ValueError):
        canary.plan(live, frm, to)


@pytest.mark.parametrize("mutate", [
    lambda s: s.update(fingerprint=""),
    lambda s: s.update(name="other"),
    lambda s: s["pathMatchers"][0].update(routeRules=[{}]),
    lambda s: s["pathMatchers"][0].update(defaultService=canary.ROOT + "other"),
    lambda s: s["pathMatchers"][0]["pathRules"].append({"paths": ["/v2/desktop/*"], "service": canary.ROOT + "other"}),
    lambda s: s["pathMatchers"][0]["pathRules"].append({"paths": [canary.PATH], "service": canary.ROOT + "other"}),
])
def test_plan_refuses_unexpected_live_maps(mutate):
    live = snapshot()
    mutate(live)
    with pytest.raises(ValueError):
        canary.plan(live, 0, 1)


@pytest.mark.parametrize("weight", canary.STAGES)
def test_plan_refuses_drifted_rollback_destination(weight):
    rules = [canary.rule(weight)] if weight else []
    other = canary.ROOT + "other"
    for live in (
        snapshot(*rules, default=other),
        snapshot(*rules, {"paths": ["/v2/desktop/*"], "service": other}),
    ):
        with pytest.raises(ValueError, match="does not fall through to the backend incumbent"):
            canary.current_weight(live)
        with pytest.raises(ValueError, match="does not fall through to the backend incumbent"):
            canary.plan(live, weight, 0)


def test_more_specific_wildcard_to_incumbent_is_accepted():
    live = snapshot({"paths": ["/v2/desktop/*"], "service": canary.INCUMBENT}, default=canary.ROOT + "other")
    assert canary.current_weight(live) == 0
    active = apply(live, canary.plan(live, 0, 1))
    assert canary.current_weight(active) == 1
    assert apply(active, canary.plan(active, 1, 0)) == live


# --- SLO gate --------------------------------------------------------------------------------

def observation(weight=1, **changes):
    obs = {
        "path": canary.PATH, "weight": weight, "revisions": [REVISION], "window_minutes": 60,
        "canary": {"requests": 1000, "status_5xx": 0, "p99_ms": 120,
                   "non_get": {"requests": 3, "status_405": 3, "options_status_200_or_400": 0}},
        "incumbent": {"requests": 99000, "status_5xx": 10, "p99_ms": 150},
        "parity": {"samples": 50, "body_mismatches": 0, "header_mismatches": 0,
                   "canary_headers": {"Content-Type": "application/json"}},
    }
    for key, value in changes.items():
        section, _, field = key.partition("__")
        if field:
            obs[section][field] = value
        else:
            obs[section] = value
    return obs


@pytest.mark.parametrize(("weight", "decision", "to"), [(1, "ADVANCE", 10), (10, "ADVANCE", 50), (50, "ADVANCE", 100)])
def test_gate_advances_one_stage_on_a_clean_window(weight, decision, to):
    assert canary.gate(observation(weight), REVISION, weight) == {"decision": decision, "to_weight": to, "reasons": []}


EMPTY = {"requests": 0, "status_5xx": 0, "p99_ms": 0}
BASELINE = {"requests": 50000, "status_5xx": 5, "p99_ms": 150}


def test_full_stage_compares_against_the_carried_baseline():
    # At 100% the incumbent arm is empty: a healthy canary must not roll back against p99 0.
    obs = observation(100, incumbent=EMPTY, baseline=BASELINE)
    assert canary.gate(obs, REVISION, 100) == {"decision": "SERVING", "to_weight": 100, "reasons": []}
    slow = observation(100, incumbent=EMPTY, baseline=BASELINE, canary__p99_ms=400)
    assert canary.gate(slow, REVISION, 100)["decision"] == "ROLLBACK"


def test_full_stage_leftover_incumbent_requests_do_not_replace_the_baseline():
    # 2026-12-22T14:31Z: 23 leftover Python requests at 403.2 ms rolled back a healthy wave on p99.
    obs = observation(100, canary__requests=1808, canary__p99_ms=590.8,
                      incumbent={"requests": 23, "status_5xx": 0, "p99_ms": 403.2},
                      baseline={"requests": 2306, "status_5xx": 0, "p99_ms": 1382.1})
    assert canary.gate(obs, REVISION, 100) == {"decision": "SERVING", "to_weight": 100, "reasons": []}


def test_full_stage_without_a_baseline_holds_but_absolute_limits_still_roll_back():
    assert canary.gate(observation(100, incumbent=EMPTY), REVISION, 100) == {"decision": "HOLD", "to_weight": 100, "reasons": ["baseline"]}
    for change in ({"canary__p99_ms": 1500}, {"canary__status_5xx": 5}):
        assert canary.gate(observation(100, incumbent=EMPTY, **change), REVISION, 100)["decision"] == "ROLLBACK"


def test_gate_refuses_an_empty_baseline():
    with pytest.raises(ValueError):
        canary.gate(observation(100, incumbent=EMPTY, baseline=EMPTY), REVISION, 100)


@pytest.mark.parametrize(("changes", "reason"), [
    ({"canary__status_5xx": 2}, "5xx"),
    ({"canary__p99_ms": 400}, "p99"),
    ({"canary__p99_ms": 1001, "incumbent__p99_ms": 2000}, "p99"),
    ({"parity__body_mismatches": 1}, "parity"),
    ({"parity__header_mismatches": 1}, "parity"),
    ({"parity__canary_headers": {"content-type": "text/html"}}, "header:content-type"),
    ({"canary__non_get": {"requests": 2, "status_405": 1, "options_status_200_or_400": 0}}, "method"),
])
def test_gate_rolls_back_to_zero_on_any_breach(changes, reason):
    result = canary.gate(observation(**changes), REVISION, 1)
    assert result["decision"] == "ROLLBACK" and result["to_weight"] == 0 and reason in result["reasons"]


def test_gate_exempts_preflights_from_the_method_check():
    # One allowed and one refused preflight, alongside three 405s.
    obs = observation(canary__non_get={"requests": 5, "status_405": 3, "options_status_200_or_400": 2})
    assert canary.gate(obs, REVISION, 1) == {"decision": "ADVANCE", "to_weight": 10, "reasons": []}

    # A POST or a plain OPTIONS with an unexpected status is still a breach.
    obs["canary"]["non_get"]["requests"] += 1
    assert canary.gate(obs, REVISION, 1) == {"decision": "ROLLBACK", "to_weight": 0, "reasons": ["method"]}


def test_gate_rolls_back_even_on_thin_data():
    obs = observation(canary__requests=10, canary__status_5xx=1, window_minutes=5)
    assert canary.gate(obs, REVISION, 1)["decision"] == "ROLLBACK"


@pytest.mark.parametrize(("changes", "reason"), [
    ({"window_minutes": 14}, "window"), ({"canary__requests": 100}, "requests"), ({"parity__samples": 0}, "parity"),
])
def test_gate_holds_on_thin_data(changes, reason):
    assert canary.gate(observation(**changes), REVISION, 1) == {"decision": "HOLD", "to_weight": 1, "reasons": [reason]}


@pytest.mark.parametrize(("obs", "revision", "weight"), [
    (observation(revisions=[REVISION, "b" * 40]), REVISION, 1),
    (observation(revisions=["b" * 40]), REVISION, 1),
    (observation(), "latest", 1),
    (observation(), REVISION, 0),
    (observation(weight=10), REVISION, 1),
    (observation(path="/v2/desktop/update-feed/windows"), REVISION, 1),
    (observation(canary__status_5xx=2000), REVISION, 1),
    (observation(canary__requests=-1), REVISION, 1),
    (observation(canary__p99_ms=float("nan")), REVISION, 1),
])
def test_gate_refuses_unattributable_observations(obs, revision, weight):
    with pytest.raises(ValueError):
        canary.gate(obs, revision, weight)


def test_cli_plan_and_gate(tmp_path):
    (tmp_path / "map.json").write_text(json.dumps(snapshot()))
    (tmp_path / "obs.json").write_text(json.dumps(observation()))
    run = lambda *a: json.loads(subprocess.check_output([sys.executable, HERE / "canary.py", *a]))
    refused = subprocess.run([sys.executable, HERE / "canary.py", "plan", tmp_path / "map.json", "--from-weight", "0", "--to-weight", "1"],
                             capture_output=True, text=True)
    assert refused.returncode == 2 and "cannot go below 100%" in refused.stderr
    assert run("gate", tmp_path / "obs.json", "--revision", REVISION, "--weight", "1")["decision"] == "ADVANCE"
    assert subprocess.run([sys.executable, HERE / "canary.py", "plan", tmp_path / "map.json", "--from-weight", "0", "--to-weight", "10"],
                          capture_output=True).returncode == 2


@pytest.mark.parametrize(("frm", "to"), [(100, 0), (0, 0), (0, 1), (10, 50)])
def test_the_real_contract_never_plans_update_policy_below_100(monkeypatch, frm, to):
    monkeypatch.setitem(canary.CONTRACT, "graduated", True)
    with pytest.raises(ValueError, match="cannot go below 100%"):
        canary.plan(snapshot(), frm, to)


def test_contract_graduated_with_its_python_handler_deleted():
    contract = json.loads((HERE / "canary.json").read_text())
    assert contract["method"] == "GET" and contract["inverseWeight"] == 0 and contract["stages"][0] == 0
    assert contract["graduated"]
    router = (HERE.parents[2] / "backend/routers/updates.py").read_text()
    assert '"/v2/desktop/update-policy"' not in router
