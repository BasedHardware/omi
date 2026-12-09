"""Exercise the production batch rollout gate without contacting GKE."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / ".github/scripts/deploy_diarizer_batch.py"
SPEC = importlib.util.spec_from_file_location("deploy_diarizer_batch", SCRIPT)
deploy_batch = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = deploy_batch
SPEC.loader.exec_module(deploy_batch)

DIGEST = "sha256:" + "a" * 64


def deployment(name, image="gcr.io/omi/diarizer@sha256:" + "b" * 64, replicas=1):
    return {
        "kind": "Deployment",
        "metadata": {"name": name},
        "spec": {
            "replicas": replicas,
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": {"containers": [{"name": "diarizer", "image": image}]},
            },
        },
    }


class FakeRuntime:
    def __init__(self, *, fallback_replicas=1, fallback_image=None, queue_empty=True, change_fallback_on_drain=False):
        current_image = "gcr.io/omi/diarizer@sha256:" + "b" * 64
        self.deployments = {
            "prod-omi-diarizer-batch": deployment("primary", current_image),
            "prod-omi-diarizer-batch-fallback": deployment(
                "fallback", fallback_image or current_image, fallback_replicas
            ),
        }
        self.queue_empty = queue_empty
        self.change_fallback_on_drain = change_fallback_on_drain
        self.calls = []

    def run(self, argv, **kwargs):
        self.calls.append(argv)
        stdout = ""
        if (
            self.change_fallback_on_drain
            and argv[:2] == ["helm", "upgrade"]
            and any("prod_omi_diarizer_batch_drain_values.yaml" in item for item in argv)
        ):
            self.deployments["prod-omi-diarizer-batch-fallback"]["spec"]["template"]["metadata"]["labels"][
                "changed"
            ] = "true"
        if argv[:3] == ["kubectl", "get", "deployment"]:
            name = argv[3]
            value = self.deployments.get(name)
            stdout = json.dumps(value) if value else ""
        elif argv[:3] == ["kubectl", "get", "--raw"]:
            sample = "0" if self.queue_empty else "2"
            stdout = json.dumps({"items": [{"value": sample}]})
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")


def deploy(runtime, *, monotonic=lambda: 0.0, sleep=lambda _: None):
    deploy_batch.deploy(
        release="prod-omi-diarizer-batch",
        namespace="prod-omi-backend",
        chart="./backend/charts/diarizer",
        base_values="./backend/charts/diarizer/prod_omi_diarizer_values.yaml",
        steady_values="./backend/charts/diarizer/prod_omi_diarizer_batch_values.yaml",
        drain_values="./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml",
        image_digest=DIGEST,
        runner=runtime.run,
        monotonic=monotonic,
        sleep=sleep,
    )


def test_serving_fallback_stays_on_old_image_until_drain_window_finishes():
    runtime = FakeRuntime()
    elapsed = [0.0]
    deploy(runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))

    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 3
    assert "--reuse-values" in helm_calls[0]
    assert "gateway.connectionDrainingSeconds=900" in helm_calls[0]
    assert "--reuse-values" in helm_calls[1]
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml" in helm_calls[1]
    assert not any("image.digest=" in item or "image.tag=" in item for item in helm_calls[1])
    assert "--reuse-values" not in helm_calls[2]
    assert f"image.digest={DIGEST}" in helm_calls[2]
    policy_wait = next(i for i, call in enumerate(runtime.calls) if call[:2] == ["kubectl", "wait"])
    assert runtime.calls.index(helm_calls[0]) < policy_wait < runtime.calls.index(helm_calls[1])
    assert elapsed[0] >= deploy_batch.CONNECTION_DRAIN_SECONDS
    assert runtime.calls.index(helm_calls[1]) < runtime.calls.index(helm_calls[2])


def test_release_without_live_fallback_uses_the_steady_upgrade_directly():
    runtime = FakeRuntime(fallback_replicas=0)
    deploy(runtime)
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 1
    assert "--reuse-values" not in helm_calls[0]
    assert f"image.digest={DIGEST}" in helm_calls[0]
    assert not any(call[:2] == ["kubectl", "wait"] for call in runtime.calls)


def test_mismatched_live_images_refuse_routing_changes():
    runtime = FakeRuntime(fallback_image="gcr.io/omi/diarizer@sha256:" + "c" * 64)
    with pytest.raises(RuntimeError, match="images differ"):
        deploy(runtime)
    assert not any(call[0] == "helm" for call in runtime.calls)


def test_changed_fallback_template_refuses_to_start_the_drain_wait():
    runtime = FakeRuntime(change_fallback_on_drain=True)
    with pytest.raises(RuntimeError, match="pod template"):
        deploy(runtime)
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 2
    assert not any(call[:3] == ["kubectl", "get", "--raw"] for call in runtime.calls)


def test_nonzero_queue_times_out_without_removing_fallback():
    runtime = FakeRuntime(queue_empty=False)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="keeping the fallback"):
        deploy(
            runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)
        )
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 2
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml" in helm_calls[1]
