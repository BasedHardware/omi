"""A lone --finished-at is checked against the server's default start (now)."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from omi_cli.main import app

PAST = "2026-01-01T10:30:00Z"


def _segments(tmp_path):
    f = tmp_path / "segments.json"
    f.write_text('[{"text": "hi", "start": 0, "end": 1}]', encoding="utf-8")
    return str(f)


@pytest.mark.parametrize("command", ["create", "from-segments"])
def test_past_finished_at_without_started_at_is_rejected_locally(
    authed_profile, respx_mock, cli_runner, tmp_path, command
):
    # The server defaults started_at to now, so this request could only 422
    # ("finished_at must be after started_at") after spending an hourly write.
    target = ["--text", "call notes"] if command == "create" else [_segments(tmp_path)]
    result = cli_runner.invoke(app, ["--json", "conversation", command, *target, "--finished-at", PAST])
    assert result.exit_code == 1
    assert "invalid datetime range" in result.stderr.lower()
    assert not respx_mock.calls


@pytest.mark.parametrize("command,path", [("create", ""), ("from-segments", "/from-segments")])
def test_future_finished_at_without_started_at_still_reaches_api(
    authed_profile, respx_mock, cli_runner, tmp_path, command, path
):
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    route = respx_mock.post(f"/v1/dev/user/conversations{path}").respond(json={"id": "c1"})
    target = ["--text", "call notes"] if command == "create" else [_segments(tmp_path)]
    result = cli_runner.invoke(app, ["--json", "conversation", command, *target, "--finished-at", future])
    assert result.exit_code == 0, result.output
    assert json.loads(route.calls.last.request.content)["finished_at"] == future
