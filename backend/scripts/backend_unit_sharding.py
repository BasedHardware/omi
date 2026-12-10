#!/usr/bin/env python3
"""Plan and apply the deterministic weighted LPT backend unit shard deal."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

DEFAULT_WEIGHT = 1.70  # mean measured wall seconds below the weights table's 2s floor
TYPECHECK_WEIGHT = 400.0  # ~100s of fixed pre-test wall, charged at four worker lanes
TYPECHECK_SECONDS = TYPECHECK_WEIGHT / 4
PREFLIGHT_SECONDS = 30.0  # fixed test-preflight allowance inside the shard wall timer
DEFAULT_WORKER_LANES = 4  # ubuntu-latest standard runner; override from the live runner
MAX_SHARDS = 8
# The gate the workflow's shard step enforces; keep in step with
# BACKEND_UNIT_STEP_BUDGET_SECONDS in .github/workflows/backend-unit-tests.yml.
DEFAULT_STEP_BUDGET_SECONDS = 1200
# Fraction of the gate the plan aims at. 0.6 x 1200 keeps the 720s planning
# wall that the current shard counts were sized for (0.8 x 900).
DEFAULT_TARGET_FRACTION = 0.6


def read_paths(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_weights(path: Path) -> dict[str, float]:
    measured: dict[str, float] = {}
    if path.is_file():
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip() and not line.startswith("#"):
                    name, seconds = line.rstrip("\n").split("\t")
                    measured[name] = float(seconds)
    return measured


def deal(
    paths: list[str], total: int, measured: dict[str, float], will_typecheck: bool
) -> tuple[list[list[str]], list[float]]:
    """Return ordered shard paths and estimated loads using the CI LPT rules."""
    if not 1 <= total <= MAX_SHARDS:
        raise ValueError(f"shard count must be between 1 and {MAX_SHARDS}")

    weights = {path: measured.get(path, DEFAULT_WEIGHT) for path in paths}
    loads = [0.0] * total
    counts = [0] * total
    assigned: dict[str, int] = {}

    # The estimator also prices shard 1 when a single shard runs the typecheck.
    # Production partitioning only needs this reservation for multi-shard runs.
    if will_typecheck:
        loads[0] += TYPECHECK_WEIGHT

    deal_order = sorted(paths, key=lambda path: (-weights[path], path))
    for path in deal_order:
        target = min(range(total), key=lambda index: (loads[index], counts[index], index))
        loads[target] += weights[path]
        counts[target] += 1
        assigned[path] = target

    shards = [[path for path in deal_order if assigned[path] == index] for index in range(total)]
    return shards, loads


def estimated_wall_seconds(
    shards: list[list[str]],
    measured: dict[str, float],
    will_typecheck: bool,
    worker_lanes: int,
    preflight_seconds: float = PREFLIGHT_SECONDS,
) -> list[float]:
    """Estimate each shard wall using the same file weights and parallel lanes."""
    if worker_lanes < 1:
        raise ValueError("worker lane count must be positive")
    walls = []
    for index, paths in enumerate(shards):
        lane_loads = [0.0] * worker_lanes
        for path in sorted(paths, key=lambda item: (-measured.get(item, DEFAULT_WEIGHT), item)):
            lane = min(range(worker_lanes), key=lambda worker: (lane_loads[worker], worker))
            lane_loads[lane] += measured.get(path, DEFAULT_WEIGHT)
        wall = max(lane_loads, default=0.0) + preflight_seconds
        if index == 0 and will_typecheck:
            wall += TYPECHECK_SECONDS
        walls.append(wall)
    return walls


def choose_shards(
    paths: list[str],
    measured: dict[str, float],
    will_typecheck: bool,
    step_budget_seconds: int = DEFAULT_STEP_BUDGET_SECONDS,
    target_fraction: float = DEFAULT_TARGET_FRACTION,
    max_shards: int = MAX_SHARDS,
    worker_lanes: int = DEFAULT_WORKER_LANES,
) -> dict[str, object]:
    """Choose the smallest 1..N LPT deal below the cushioned step budget."""
    if not 0 < target_fraction < 1:
        raise ValueError("target fraction must be between 0 and 1")
    if not 1 <= max_shards <= MAX_SHARDS:
        raise ValueError(f"maximum shard count must be between 1 and {MAX_SHARDS}")
    if worker_lanes < 1:
        raise ValueError("worker lane count must be positive")

    target_seconds = step_budget_seconds * target_fraction
    for count in range(1, max_shards + 1):
        shards, _ = deal(paths, count, measured, will_typecheck)
        walls = estimated_wall_seconds(shards, measured, will_typecheck, worker_lanes)
        if max(walls, default=0.0) <= target_seconds:
            return {
                "shard_count": count,
                "shards": list(range(1, count + 1)),
                "estimated_loads_seconds": [round(wall, 2) for wall in walls],
                "target_seconds": round(target_seconds, 2),
                "target_met": True,
            }

    shards, _ = deal(paths, max_shards, measured, will_typecheck)
    walls = estimated_wall_seconds(shards, measured, will_typecheck, worker_lanes)
    return {
        "shard_count": max_shards,
        "shards": list(range(1, max_shards + 1)),
        "estimated_loads_seconds": [round(wall, 2) for wall in walls],
        "target_seconds": round(target_seconds, 2),
        "target_met": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection", type=Path, required=True, help="selected backend-relative test paths")
    parser.add_argument(
        "--weights",
        type=Path,
        default=Path(__file__).with_name("backend_unit_shard_weights.tsv"),
        help="measured per-file wall weights",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="print a JSON shard-count plan")
    mode.add_argument("--partition", help="print one LPT partition as TOTAL/INDEX")
    parser.add_argument("--will-typecheck", choices=("true", "false"), default="true")
    parser.add_argument("--step-budget-seconds", type=int, default=DEFAULT_STEP_BUDGET_SECONDS)
    parser.add_argument("--target-fraction", type=float, default=DEFAULT_TARGET_FRACTION)
    parser.add_argument("--max-shards", type=int, default=MAX_SHARDS)
    parser.add_argument("--worker-lanes", type=int, default=DEFAULT_WORKER_LANES)
    args = parser.parse_args()

    paths = read_paths(args.selection)
    measured = read_weights(args.weights)
    will_typecheck = args.will_typecheck == "true"
    if args.plan:
        print(
            json.dumps(
                choose_shards(
                    paths,
                    measured,
                    will_typecheck,
                    step_budget_seconds=args.step_budget_seconds,
                    target_fraction=args.target_fraction,
                    max_shards=args.max_shards,
                    worker_lanes=args.worker_lanes,
                ),
                separators=(",", ":"),
            )
        )
        return 0

    try:
        total_text, index_text = args.partition.split("/", 1)
        total, index = int(total_text), int(index_text)
    except (ValueError, AttributeError):
        parser.error("--partition must be TOTAL/INDEX")
    if not 1 <= index <= total <= MAX_SHARDS:
        parser.error(f"--partition must satisfy 1 <= INDEX <= TOTAL <= {MAX_SHARDS}")
    shards, _ = deal(paths, total, measured, will_typecheck)
    for path in shards[index - 1]:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
