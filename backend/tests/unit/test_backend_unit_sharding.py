from __future__ import annotations

import os
from pathlib import Path
import subprocess
import zlib

from scripts.backend_unit_sharding import MAX_SHARDS, choose_shards, deal, read_paths, read_weights

BACKEND_DIR = Path(__file__).resolve().parents[2]
CHANGED_TEST = "tests/unit/test_backend_unit_sharding.py"


def test_weighted_lpt_partition_is_deterministic_and_lossless():
    paths = ["tests/unit/test_c.py", "tests/unit/test_a.py", "tests/unit/test_b.py"]
    measured = {
        "tests/unit/test_a.py": 10.0,
        "tests/unit/test_b.py": 6.0,
        "tests/unit/test_c.py": 4.0,
    }

    first, loads = deal(paths, 2, measured, will_typecheck=True)
    second, second_loads = deal(list(reversed(paths)), 2, measured, will_typecheck=True)

    assert first == second
    assert loads == second_loads
    assert sorted(path for shard in first for path in shard) == sorted(paths)
    assert len(set(path for shard in first for path in shard)) == len(paths)


def test_small_selection_uses_one_shard_below_cushioned_budget():
    plan = choose_shards(
        ["tests/unit/test_small.py"],
        {"tests/unit/test_small.py": 200.0},
        will_typecheck=True,
    )

    assert plan["shard_count"] == 1
    assert plan["shards"] == [1]
    assert plan["estimated_loads_seconds"] == [330.0]
    assert plan["target_seconds"] == 720.0
    assert plan["target_met"] is True


def test_planner_chooses_smallest_lpt_count_under_target():
    paths = [f"tests/unit/test_{index}.py" for index in range(24)]
    measured = {path: 150.0 for path in paths}

    plan = choose_shards(paths, measured, will_typecheck=True)

    assert plan["shard_count"] == 2
    assert plan["estimated_loads_seconds"] == [580.0, 630.0]
    assert plan["target_met"] is True


def test_unshardable_file_stays_at_eight_and_exposes_budget_risk():
    plan = choose_shards(
        ["tests/unit/test_heavy.py"],
        {"tests/unit/test_heavy.py": 1_000.0},
        will_typecheck=True,
    )

    assert plan["shard_count"] == MAX_SHARDS
    assert max(plan["estimated_loads_seconds"]) > plan["target_seconds"]
    assert plan["target_met"] is False


def test_partition_rejects_counts_above_workflow_maximum():
    try:
        deal(["tests/unit/test_a.py"], MAX_SHARDS + 1, {}, will_typecheck=False)
    except ValueError as error:
        assert "between 1 and 8" in str(error)
    else:
        raise AssertionError("planner accepted a shard count above the workflow maximum")


def _prepare_main_shards(tmp_path, *, base=None):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "backend").mkdir()
    os.symlink(BACKEND_DIR / "scripts", repo / "backend/scripts")
    changed_files = repo / "scripts/changed-files"
    changed_files.write_text(f"#!/usr/bin/env bash\necho backend/{CHANGED_TEST}\n", encoding="utf-8")
    changed_files.chmod(0o755)
    git = ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "last green main"], check=True)
    if base is None:
        base = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()

    output = tmp_path / "github-output"
    result = subprocess.run(
        ["bash", "backend/scripts/prepare_backend_unit_shards.sh"],
        cwd=repo,
        env=os.environ
        | {
            "APPLIES": "true",
            "BACKEND_UNIT_GRAPH_SELECTION": "1",
            "GITHUB_OUTPUT": str(output),
            "RUNNER_TEMP": str(tmp_path),
            "UNIT_MODE": "main",
            "UNIT_MAIN_BASE": base,
            "UNIT_ROTATION": "3/8",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())


def test_main_push_plans_its_shard_count_over_the_changes_and_the_rotation(tmp_path, isolated_git_env):
    outputs = _prepare_main_shards(tmp_path)

    selected = read_paths(tmp_path / "backend-unit-selection/selected-tests.txt")
    unit_tests = [path.relative_to(BACKEND_DIR).as_posix() for path in (BACKEND_DIR / "tests/unit").glob("test_*.py")]
    rotation = {test for test in unit_tests if zlib.crc32(test.encode("utf-8")) % 8 == 3}
    assert rotation
    assert rotation | {CHANGED_TEST} <= set(selected)
    plan = choose_shards(
        selected, read_weights(BACKEND_DIR / "scripts/backend_unit_shard_weights.tsv"), will_typecheck=True
    )
    count = plan["shard_count"]
    assert outputs == {
        "mode": "main",
        "has_changed_files": "true",
        "shard_count": str(count),
        "shards": "[" + ",".join(str(index) for index in range(1, count + 1)) + "]",
        "history_required": "true",
    }
    assert count < MAX_SHARDS


def test_main_push_without_an_ancestor_base_still_runs_everything_on_every_shard(tmp_path, isolated_git_env):
    outputs = _prepare_main_shards(tmp_path, base="a" * 40)

    assert (outputs["mode"], outputs["shard_count"]) == ("all", str(MAX_SHARDS))
