from __future__ import annotations

from scripts.backend_unit_sharding import MAX_SHARDS, choose_shards, deal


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
