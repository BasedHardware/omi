"""`omi goal update --clear-unit` must clear the label without inventing a metric.

The goal PATCH merge drops explicit nulls for the legacy metric fields, `unit`
included, so `{"unit": null}` leaves the stored label in place; an empty string
is the value the API stores as "no unit". Any unit patch also makes the API
build a metric, so a goal without one (a qualitative goal) must not be sent a
unit patch, or it would become a 0/0 scale goal.
"""

from __future__ import annotations

import json

import httpx

from omi_cli.main import app

METRIC = {"type": "numeric", "current": 5.0, "target": 20.0, "unit": "minutes"}


def _patch_recorder(stored: dict, calls: list) -> object:
    def apply_patch(request: httpx.Request) -> httpx.Response:
        patch = json.loads(request.content)
        calls.append(patch)
        # Same merge rule as the API: a null metric field is ignored, not applied.
        stored.update({k: v for k, v in patch.items() if v is not None})
        return httpx.Response(200, json=stored)

    return apply_patch


def test_clear_unit_removes_the_unit_of_a_metric_goal(authed_profile, respx_mock, cli_runner) -> None:
    stored = {"id": "g1", "title": "Read", "metric": METRIC, "unit": "minutes"}
    calls: list = []
    respx_mock.get("/v1/dev/user/goals/g1").mock(return_value=httpx.Response(200, json=stored))
    respx_mock.patch("/v1/dev/user/goals/g1").mock(side_effect=_patch_recorder(stored, calls))

    result = cli_runner.invoke(app, ["--json", "goal", "update", "g1", "--clear-unit"])

    assert result.exit_code == 0, result.output
    assert calls == [{"unit": ""}]
    assert json.loads(result.stdout)["unit"] == ""


def test_clear_unit_leaves_a_qualitative_goal_unchanged(authed_profile, respx_mock, cli_runner) -> None:
    stored = {"id": "g2", "title": "Journal", "metric": None, "unit": None}
    respx_mock.get("/v1/dev/user/goals/g2").mock(return_value=httpx.Response(200, json=stored))
    patch_route = respx_mock.patch("/v1/dev/user/goals/g2")

    result = cli_runner.invoke(app, ["--json", "goal", "update", "g2", "--clear-unit"])

    assert result.exit_code == 0, result.output
    assert not patch_route.called
    assert json.loads(result.stdout)["metric"] is None


def test_clear_unit_on_a_qualitative_goal_still_sends_other_fields(authed_profile, respx_mock, cli_runner) -> None:
    stored = {"id": "g3", "title": "Journal", "metric": None, "unit": None}
    calls: list = []
    respx_mock.get("/v1/dev/user/goals/g3").mock(return_value=httpx.Response(200, json=stored))
    respx_mock.patch("/v1/dev/user/goals/g3").mock(side_effect=_patch_recorder(stored, calls))

    result = cli_runner.invoke(app, ["--json", "goal", "update", "g3", "--title", "Journal daily", "--clear-unit"])

    assert result.exit_code == 0, result.output
    assert calls == [{"title": "Journal daily"}]


def test_clear_unit_with_a_metric_option_skips_the_read(authed_profile, respx_mock, cli_runner) -> None:
    stored = {"id": "g4", "title": "Run", "metric": None, "unit": None}
    calls: list = []
    get_route = respx_mock.get("/v1/dev/user/goals/g4")
    respx_mock.patch("/v1/dev/user/goals/g4").mock(side_effect=_patch_recorder(stored, calls))

    result = cli_runner.invoke(app, ["--json", "goal", "update", "g4", "--target", "10", "--clear-unit"])

    assert result.exit_code == 0, result.output
    assert not get_route.called
    assert calls == [{"target_value": 10.0, "unit": ""}]


def test_clear_unit_without_read_scope_explains_why(authed_profile, respx_mock, cli_runner) -> None:
    respx_mock.get("/v1/dev/user/goals/g5").mock(
        return_value=httpx.Response(403, json={"detail": "Missing scope goals:read"})
    )
    patch_route = respx_mock.patch("/v1/dev/user/goals/g5")

    result = cli_runner.invoke(app, ["goal", "update", "g5", "--clear-unit"], env={"COLUMNS": "200"})

    assert result.exit_code == 2
    assert not patch_route.called
    assert "--clear-unit needs read access to the goal" in result.stderr
