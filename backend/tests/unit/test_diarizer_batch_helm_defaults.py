"""Regression pins for the diarizer-batch release autoscaling contract.

The batch diarizer holds one n1-standard-8 + T4 node per replica. Production
scales on the busiest ready pod's queue-depth metric; development retains its
per-pod metric. The gauge reports 0..3 (AdmissionQueue capacity,
backend/diarizer/admission.py). These pins keep the production target below
the metric ceiling and the no-warm-pod, one-replica floor.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CHART_DIR = ROOT / "backend" / "charts" / "diarizer"
PROD_VALUES = CHART_DIR / "prod_omi_diarizer_values.yaml"
BATCH_VALUES = CHART_DIR / "prod_omi_diarizer_batch_values.yaml"


def _admission_capacity() -> int:
    """Import backend.diarizer.admission without importing the app package."""
    spec = importlib.util.spec_from_file_location(
        "marginfleet_admission_probe", ROOT / "backend" / "diarizer" / "admission.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    queue = module.AdmissionQueue()
    try:
        return queue.pending.maxsize
    finally:
        queue.executor.shutdown(wait=False)


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _render() -> dict:
    helm = shutil.which("helm")
    if helm is None:
        pytest.skip("helm is not installed")
    output = subprocess.check_output(
        [
            helm,
            "template",
            "prod-omi-diarizer-batch",
            str(CHART_DIR),
            "-f",
            str(PROD_VALUES),
            "-f",
            str(BATCH_VALUES),
            "--set-string",
            "image.tag=diarizer-batch-contract-test",
        ],
        text=True,
    )
    objects = [obj for obj in yaml.load_all(output, Loader=yaml.CSafeLoader) if obj]
    by_kind: dict[str, list[dict]] = {}
    for obj in objects:
        by_kind.setdefault(obj["kind"], []).append(obj)
    hpas = by_kind.get("HorizontalPodAutoscaler", [])
    assert len(hpas) == 1, f"expected exactly one HPA, rendered {len(hpas)}"
    return hpas[0]


def test_batch_values_pin_queue_depth_target_and_floor():
    values = _load(BATCH_VALUES)["autoscaling"]
    assert values["enabled"] is True
    assert values["minReplicas"] == 1, "floor is David-only at 1; see file header"
    assert values["maxReplicas"] == 5
    assert _load(BATCH_VALUES)["warmFallback"]["enabled"] is False
    target = values["queueDepthExternalValue"]
    assert target == 1.5
    assert values["requestLatencyP99"] is None, "batch release must not scale on live p99"


def test_batch_queue_depth_target_stays_below_metric_ceiling():
    capacity = _admission_capacity()
    target = _load(BATCH_VALUES)["autoscaling"]["queueDepthExternalValue"]
    assert target < capacity, (
        f"the queue-depth gauge reports 0..{capacity} (AdmissionQueue capacity); at "
        f"target >= {capacity} a saturated pod reads at or below target and the HPA "
        "never scales out while CapacityExceeded rejects uploads (Luna r1 P1)"
    )


def test_batch_hpa_renders_single_busiest_pod_metric():
    spec = _render()["spec"]
    assert spec["minReplicas"] == 1
    assert spec["maxReplicas"] == 5
    metrics = spec["metrics"]
    assert len(metrics) == 1, f"expected only the queue-depth metric, got {metrics}"
    external = metrics[0]["external"]
    assert external["metric"]["name"] == "omi_diarization_v2_queue_depth_max"
    assert external["target"] == {"type": "Value", "value": "1.5"}


def test_prod_zero_overlay_holds_zero_replicas_with_no_hpa_and_keeps_routing_objects():
    """SCA-8387: the zero overlay renders an explicit 0 and no HPA; Services/routes stay for rollback."""
    helm = shutil.which("helm")
    if helm is None:
        pytest.skip("helm is not installed")

    def render(*extra: Path) -> list[dict]:
        argv = [
            helm,
            "template",
            "prod-omi-diarizer-batch",
            str(CHART_DIR),
            "-f",
            str(PROD_VALUES),
            "-f",
            str(BATCH_VALUES),
        ]
        for path in extra:
            argv.extend(["-f", str(path)])
        argv.extend(["--set-string", "image.tag=", "--set-string", "image.digest=sha256:" + "a" * 64])
        return [doc for doc in yaml.safe_load_all(subprocess.check_output(argv, text=True)) if doc]

    steady = render()
    zero = render(CHART_DIR / "prod_omi_diarizer_batch_zero_values.yaml")
    kinds = lambda docs: {(d["kind"], d["metadata"]["name"]) for d in docs}
    assert kinds(zero) == kinds(steady) - {("HorizontalPodAutoscaler", "prod-omi-diarizer-batch")}
    deployment = next(d for d in zero if d["kind"] == "Deployment")
    prior = next(d for d in steady if d["kind"] == "Deployment")
    assert deployment["spec"]["replicas"] == 0
    assert deployment["spec"]["template"] == prior["spec"]["template"]
    # Rollback (overlay removed) restores the HPA-owned one-replica floor.
    assert "replicas" not in prior["spec"]
    assert next(d for d in steady if d["kind"] == "HorizontalPodAutoscaler")["spec"]["minReplicas"] == 1
