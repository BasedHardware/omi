"""Run with pytest from backend-go. Requires Helm and PyYAML."""

from pathlib import Path
import subprocess

import pytest
import yaml

ROOT = Path(__file__).parent
DIGEST = "sha256:" + "a" * 64
CHARTS = ["apid", "gatewayd"]


def render(name, *options):
    data = subprocess.check_output(["helm", "template", "dark", ROOT / name, *options])
    return list(yaml.safe_load_all(data))


@pytest.mark.parametrize(("name", "port", "grace"), [("apid", 8080, 30), ("gatewayd", 8081, 65)])
def test_private_by_default(name, port, grace):
    subprocess.run(["helm", "lint", ROOT / name], check=True)
    values = yaml.safe_load((ROOT / name / "values.yaml").read_text())
    assert values["trafficEnabled"] is False
    objects = render(name)
    assert sorted(o["kind"] for o in objects) == ["Deployment", "Service"]
    service, deployment = sorted(objects, key=lambda o: o["kind"], reverse=True)
    assert service["spec"]["type"] == "ClusterIP"
    assert "selector" not in service["spec"] and "annotations" not in service["metadata"]
    assert service["spec"]["ports"] == [{"name": "http", "port": port, "targetPort": port}]
    assert deployment["spec"]["replicas"] == 0
    pod = deployment["spec"]["template"]["spec"]
    assert pod["terminationGracePeriodSeconds"] >= grace
    assert pod["automountServiceAccountToken"] is False
    assert pod["securityContext"]["runAsNonRoot"]
    (container,) = pod["containers"]
    assert container["image"] == name + ":local"
    assert container["securityContext"]["readOnlyRootFilesystem"]
    assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert container["readinessProbe"]["exec"]["command"] == ["/" + name, "--probe", "/readyz"]
    assert container["livenessProbe"]["exec"]["command"] == ["/" + name, "--probe", "/healthz"]
    if name == "apid":
        # SCA-9167: keep serving through the NEG detach (about 12.5 s plus reprogramming), then
        # leave apid's shutdown (8 s) and the ops probe window (2 s) inside the grace.
        sleep = container["lifecycle"]["preStop"]["sleep"]["seconds"]
        assert sleep >= 25 and pod["terminationGracePeriodSeconds"] >= sleep + 8 + 2 + 5
    assert {p["containerPort"] for p in container["ports"]} == {port, port + 1010}
    env = {v["name"]: v.get("value") for v in container["env"]}
    if name == "apid":
        assert container["args"] == [
            "--mode=read-only",
            "--allowlist=desktop",
            "--listen=127.0.0.1:8080",
            "--ops-listen=127.0.0.1:9090",
        ]
        assert env == {"REDIS_DB_HOST": "redis-dark", "REDIS_DB_PORT": "6379", "OMI_ENV_STAGE": "dev"}
    else:
        assert env["GATEWAYD_LISTEN_ADDR"] == "127.0.0.1:8081"
        assert env["GATEWAYD_OPS_ADDR"] == "127.0.0.1:9091"
        assert env["FIRESTORE_EMULATOR_HOST"].startswith("127.0.0.1:")
        assert env["OPENAI_BASE_URL"].startswith("http://127.0.0.1:")


@pytest.mark.parametrize("name", CHARTS)
def test_pinned_scale_up_stays_dark(name):
    objects = render(name, "--set", "replicaCount=2,image.repository=example.invalid/test,image.digest=" + DIGEST)
    assert sorted(o["kind"] for o in objects) == ["Deployment", "PodDisruptionBudget", "Service"]
    by_kind = {o["kind"]: o["spec"] for o in objects}
    deployment = by_kind["Deployment"]
    assert deployment["replicas"] == 2
    assert deployment["template"]["spec"]["containers"][0]["image"] == "example.invalid/test@" + DIGEST
    assert by_kind["PodDisruptionBudget"]["selector"] == deployment["selector"]
    assert "selector" not in by_kind["Service"]


@pytest.mark.parametrize("name", CHARTS)
@pytest.mark.parametrize("option", ["trafficEnabled=true", "image.digest=sha256:bad", "replicaCount=1"])
def test_refuses_traffic_or_unpinned_pods(name, option):
    with pytest.raises(subprocess.CalledProcessError):
        render(name, "--set", option)
