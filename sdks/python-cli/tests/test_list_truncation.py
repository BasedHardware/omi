"""A list the server cut short must not look complete."""

import json

import pytest

from omi_cli.main import app

TRUNCATED = {"X-Omi-List-Truncated": "true"}
ROWS = [{"id": "row-1"}]


@pytest.fixture(params=[("memory", "memories"), ("conversation", "conversations"), ("action-item", "action-items")])
def list_command(request, authed_profile, respx_mock, cli_runner):
    command, path = request.param

    def invoke(headers, *flags, json_mode=True):
        respx_mock.get(f"/v1/dev/user/{path}").respond(json=ROWS, headers=headers)
        args = (["--json"] if json_mode else []) + [command, "list", *flags]
        result = cli_runner.invoke(app, args)
        assert result.exit_code == 0
        return result

    return invoke


def test_truncated_list_warns_and_keeps_stdout_clean(list_command):
    result = list_command(TRUNCATED)
    assert json.loads(result.stdout) == ROWS
    warning = json.loads(result.stderr)
    assert "Incomplete list" in warning["warning"]
    assert "--limit" in warning["detail"]


def test_truncated_list_points_at_the_resume_offset(list_command):
    result = list_command({**TRUNCATED, "X-Omi-Next-Offset": "11"}, "--offset", "10")
    assert "--offset 11" in json.loads(result.stderr)["detail"]


@pytest.mark.parametrize("resume", ["10", "bad", ""])
def test_offset_that_does_not_advance_is_not_suggested(list_command, resume):
    result = list_command({**TRUNCATED, "X-Omi-Next-Offset": resume}, "--offset", "10")
    assert "--offset" not in json.loads(result.stderr)["detail"]


def test_truncated_list_warns_in_the_table_view(list_command):
    result = list_command(TRUNCATED, json_mode=False)
    assert "Incomplete list" in result.stderr
    assert "row-1" in result.stdout


@pytest.mark.parametrize("headers", [{}, {"X-Omi-Has-More": "true", "X-Omi-Next-Offset": "1"}])
def test_ordinary_page_stays_silent(list_command, headers):
    assert list_command(headers).stderr == ""
