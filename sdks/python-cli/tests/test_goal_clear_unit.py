"""`omi goal update --clear-unit` must send a body the Developer API applies.

The goal PATCH merge drops explicit nulls for the legacy metric fields, `unit`
included, so `{"unit": null}` leaves the stored label in place. An empty string
is the value the API stores as "no unit".
"""

from __future__ import annotations

import json

import httpx

from omi_cli.main import app


def test_clear_unit_removes_the_stored_unit(authed_profile, respx_mock, cli_runner) -> None:
    stored = {"id": "g1", "title": "Read", "goal_type": "numeric", "target_value": 20.0, "unit": "minutes"}

    def apply_patch(request: httpx.Request) -> httpx.Response:
        # Same merge rule as the API: a null metric field is ignored, not applied.
        stored.update({k: v for k, v in json.loads(request.content).items() if v is not None})
        return httpx.Response(200, json=stored)

    respx_mock.patch("/v1/dev/user/goals/g1").mock(side_effect=apply_patch)
    result = cli_runner.invoke(app, ["--json", "goal", "update", "g1", "--clear-unit"])

    assert result.exit_code == 0, result.output
    assert stored["unit"] == ""
    assert json.loads(result.stdout)["unit"] == ""
