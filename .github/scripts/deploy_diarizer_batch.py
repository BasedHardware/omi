"""Deploy the production batch diarizer while preserving its serving fallback through drain."""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import re
import subprocess
import sys
import time
from typing import Callable, Sequence


Runner = Callable[..., subprocess.CompletedProcess[str]]
QUEUE_METRIC = "omi_diarization_v2_queue_depth_max"
CONNECTION_DRAIN_SECONDS = 900
QUEUE_WAIT_SECONDS = 1800


def _run(runner: Runner, argv: Sequence[str], *, capture: bool = False) -> subprocess.CompletedProcess[str]:
    return runner(list(argv), check=True, text=True, capture_output=capture)


def _deployment(runner: Runner, namespace: str, name: str) -> dict | None:
    result = _run(
        runner,
        ["kubectl", "get", "deployment", name, "-n", namespace, "--ignore-not-found", "-o", "json"],
        capture=True,
    )
    if not result.stdout.strip():
        return None
    value = json.loads(result.stdout)
    if value.get("kind") == "List" and not value.get("items"):
        return None
    return value


def _images(deployment: dict) -> tuple[tuple[str, str], ...]:
    containers = deployment.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
    return tuple((container["name"], container["image"]) for container in containers)


def _template(deployment: dict) -> str:
    return json.dumps(deployment["spec"]["template"], sort_keys=True, separators=(",", ":"))


def _upgrade(
    runner: Runner,
    release: str,
    chart: str,
    namespace: str,
    *,
    values: Sequence[str] = (),
    reuse_values: bool = False,
    sets: Sequence[tuple[str, str]] = (),
) -> None:
    argv = ["helm", "upgrade", "--install", release, chart, "--namespace", namespace]
    if reuse_values:
        argv.append("--reuse-values")
    for value_file in values:
        argv.extend(("--values", value_file))
    for key, value in sets:
        argv.extend(("--set-string", f"{key}={value}"))
    argv.extend(("--atomic", "--wait", "--timeout", "15m"))
    _run(runner, argv)


def _queue_is_empty(runner: Runner, namespace: str) -> bool:
    path = f"/apis/external.metrics.k8s.io/v1beta1/namespaces/{namespace}/{QUEUE_METRIC}"
    result = _run(runner, ["kubectl", "get", "--raw", path], capture=True)
    items = json.loads(result.stdout).get("items", [])
    if not items:
        raise RuntimeError("queue-depth metric returned no samples; keeping the fallback")
    values = [Decimal(str(item["value"])) for item in items]
    return all(value == 0 for value in values)


def _wait_for_drain(
    runner: Runner,
    namespace: str,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
    drain_seconds: int = CONNECTION_DRAIN_SECONDS,
    timeout_seconds: int = QUEUE_WAIT_SECONDS,
) -> None:
    started = monotonic()
    drain_deadline = started + drain_seconds
    timeout = started + timeout_seconds
    while True:
        empty = _queue_is_empty(runner, namespace)
        now = monotonic()
        if empty and now >= drain_deadline:
            print(f"Queue depth is zero and the {drain_seconds}-second connection drain elapsed.")
            return
        remaining = timeout - now
        if remaining <= 0:
            raise TimeoutError("queue did not reach zero within 30 minutes; keeping the fallback")
        reason = "queue depth is nonzero" if not empty else "waiting for the Gateway connection-drain window"
        print(f"Retaining the fallback: {reason}.")
        sleep(min(30, remaining))


def deploy(
    *,
    release: str,
    namespace: str,
    chart: str,
    base_values: str,
    steady_values: str,
    drain_values: str,
    image_digest: str,
    runner: Runner = subprocess.run,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest):
        raise ValueError("image digest must be sha256:<64 lowercase hex>")

    fallback_name = f"{release}-fallback"
    fallback = _deployment(runner, namespace, fallback_name)
    if fallback and int(fallback.get("spec", {}).get("replicas") or 0) > 0:
        primary = _deployment(runner, namespace, release)
        if not primary:
            raise RuntimeError("fallback exists without the primary deployment; refusing production rollout")
        old_images = _images(primary)
        old_fallback_images = _images(fallback)
        if not old_images or old_images != old_fallback_images:
            raise RuntimeError("primary and serving fallback images differ; refusing to change live routing")
        original_template = _template(fallback)

        # Reuse the live release's values so this policy-only upgrade leaves both
        # Services and the currently serving fallback pod template intact.
        _upgrade(
            runner,
            release,
            chart,
            namespace,
            reuse_values=True,
            sets=(("gateway.connectionDrainingSeconds", str(CONNECTION_DRAIN_SECONDS)),),
        )
        primary_after_policy = _deployment(runner, namespace, release)
        fallback_after_policy = _deployment(runner, namespace, fallback_name)
        if not primary_after_policy or not fallback_after_policy:
            raise RuntimeError("policy-only stage removed a serving deployment")
        if _images(primary_after_policy) != old_images or _images(fallback_after_policy) != old_fallback_images:
            raise RuntimeError("policy-only stage changed a serving image")
        if _template(fallback_after_policy) != original_template:
            raise RuntimeError("policy-only stage changed the fallback pod template")
        _run(
            runner,
            [
                "kubectl",
                "wait",
                "--namespace",
                namespace,
                "--for=condition=Accepted",
                f"gcpbackendpolicy/{release}-gw",
                "--timeout=5m",
            ],
        )

        # Keep the prior image and pod spec while the Services detach the fallback.
        _upgrade(
            runner,
            release,
            chart,
            namespace,
            values=(base_values, steady_values, drain_values),
            reuse_values=True,
        )
        primary_after = _deployment(runner, namespace, release)
        fallback_after = _deployment(runner, namespace, fallback_name)
        if not primary_after or not fallback_after or int(fallback_after.get("spec", {}).get("replicas") or 0) < 1:
            raise RuntimeError("fallback was not retained during the routing drain")
        if _images(primary_after) != old_images or _images(fallback_after) != old_fallback_images:
            raise RuntimeError("routing drain changed a live diarizer image; refusing fallback deletion")
        if _template(fallback_after) != original_template:
            raise RuntimeError("routing drain changed the fallback pod template; refusing fallback deletion")

        _wait_for_drain(runner, namespace, monotonic=monotonic, sleep=sleep)

    # A new installation or an already-drained release has no serving fallback.
    # Only this final stage applies the newly published image and steady values.
    _upgrade(
        runner,
        release,
        chart,
        namespace,
        values=(base_values, steady_values),
        sets=(("image.tag", ""), ("image.digest", image_digest)),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--chart", required=True)
    parser.add_argument("--base-values", required=True)
    parser.add_argument("--steady-values", required=True)
    parser.add_argument("--drain-values", required=True)
    parser.add_argument("--image-digest", required=True)
    args = parser.parse_args()
    try:
        deploy(
            release=args.release,
            namespace=args.namespace,
            chart=args.chart,
            base_values=args.base_values,
            steady_values=args.steady_values,
            drain_values=args.drain_values,
            image_digest=args.image_digest,
        )
    except (subprocess.CalledProcessError, RuntimeError, TimeoutError, ValueError, json.JSONDecodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
