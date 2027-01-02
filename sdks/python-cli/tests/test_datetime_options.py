"""Datetime options preserve ISO offsets and fractions in outgoing API requests."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from omi_cli.datetime_options import as_utc
from omi_cli.main import app

CASES = [
    (["action-item", "create", "test"], "--due-at", "POST", "/v1/dev/user/action-items", "due_at"),
    (["action-item", "update", "a1"], "--due-at", "PATCH", "/v1/dev/user/action-items/a1", "due_at"),
    (["action-item", "list"], "--start-date", "GET", "/v1/dev/user/action-items", "start_date"),
    (["action-item", "list"], "--end-date", "GET", "/v1/dev/user/action-items", "end_date"),
    (["conversation", "list"], "--start-date", "GET", "/v1/dev/user/conversations", "start_date"),
    (["conversation", "list"], "--end-date", "GET", "/v1/dev/user/conversations", "end_date"),
    (["conversation", "create", "--text", "test"], "--started-at", "POST", "/v1/dev/user/conversations", "started_at"),
    (
        ["conversation", "create", "--text", "test"],
        "--finished-at",
        "POST",
        "/v1/dev/user/conversations",
        "finished_at",
    ),
    (
        ["conversation", "from-segments"],
        "--started-at",
        "POST",
        "/v1/dev/user/conversations/from-segments",
        "started_at",
    ),
    (
        ["conversation", "from-segments"],
        "--finished-at",
        "POST",
        "/v1/dev/user/conversations/from-segments",
        "finished_at",
    ),
]


@pytest.mark.parametrize("command,option,method,path,field", CASES)
@pytest.mark.parametrize(
    "value,expected",
    [
        ("2026-09-08T12:30:00Z", "2026-09-08T12:30:00+00:00"),
        ("2026-09-08T12:30:00.123456+05:30", "2026-09-08T12:30:00.123456+05:30"),
        ("2026-09-08T12:30:00-04:00", "2026-09-08T12:30:00-04:00"),
        ("2026-09-08", "2026-09-08T00:00:00"),
        ("2026-09-08T12:30:00", "2026-09-08T12:30:00"),
        ("2026-09-08 12:30:00", "2026-09-08T12:30:00"),
    ],
)
def test_datetime_option_reaches_api(
    authed_profile, respx_mock, cli_runner, tmp_path, command, option, method, path, field, value, expected
):
    args = list(command)
    if "from-segments" in args:
        segments = tmp_path / "segments.json"
        segments.write_text('[{"text":"test","start":0,"end":1}]', encoding="utf-8")
        args.append(str(segments))
    if option == "--finished-at":
        # Without --started-at the server starts the conversation now, so a past end needs a start.
        args += ["--started-at", "2026-09-01T00:00:00Z"]
    route = respx_mock.request(method, path).respond(json=[] if method == "GET" else {"id": "test"})
    result = cli_runner.invoke(app, ["--json", *args, option, value])
    assert result.exit_code == 0, result.output
    assert route.call_count == 1
    request = route.calls.last.request
    actual = request.url.params[field] if method == "GET" else json.loads(request.content)[field]
    if option == "--end-date" and value == "2026-09-08":
        expected = "2026-09-08T23:59:59.999999"
    if "from-segments" in args and "+" not in expected and "-" not in expected[10:]:
        # from-segments rejects offset-free timestamps, so naive input is sent as UTC.
        expected += "+00:00"
    assert actual == expected


@pytest.mark.parametrize("resource,path", [("conversation", "conversations"), ("action-item", "action-items")])
def test_one_day_range_covers_that_day(authed_profile, respx_mock, cli_runner, resource, path):
    route = respx_mock.get(f"/v1/dev/user/{path}").respond(json=[])
    day = ["--start-date", "2026-09-08", "--end-date", "2026-09-08"]
    result = cli_runner.invoke(app, ["--json", resource, "list", *day])
    assert result.exit_code == 0, result.output
    params = route.calls.last.request.url.params
    assert params["start_date"] == "2026-09-08T00:00:00"
    assert params["end_date"] == "2026-09-08T23:59:59.999999"


@pytest.mark.parametrize("option,field", [("--started-at", "started_at"), ("--finished-at", "finished_at")])
@pytest.mark.parametrize("value", ["2026-09-11", "2026-09-11T09:30:00"])
def test_from_segments_sends_naive_datetimes_with_an_offset(
    authed_profile, respx_mock, cli_runner, tmp_path, option, field, value
):
    # The from-segments request model 422s a timestamp without a timezone offset,
    # so a naive value the CLI accepts must reach the API on the UTC axis.
    segments = tmp_path / "segments.json"
    segments.write_text('[{"text":"test","start":0,"end":1}]', encoding="utf-8")
    route = respx_mock.post("/v1/dev/user/conversations/from-segments").respond(json={"id": "c1"})
    start = ["--started-at", "2026-09-01"] if option == "--finished-at" else []
    result = cli_runner.invoke(app, ["--json", "conversation", "from-segments", str(segments), *start, option, value])
    assert result.exit_code == 0, result.output
    sent = datetime.fromisoformat(json.loads(route.calls.last.request.content)[field])
    assert sent.tzinfo is not None
    assert sent == datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def test_invalid_datetime_never_calls_api(authed_profile, respx_mock, cli_runner):
    result = cli_runner.invoke(app, ["action-item", "create", "test", "--due-at", "2026-02-30T12:00:00Z"])
    assert result.exit_code != 0
    assert "Invalid value" in result.stderr
    assert len(respx_mock.calls) == 0


def test_as_utc_reads_naive_inputs_as_utc():
    naive = datetime(2026, 10, 1, 12, 0, 0)
    converted = as_utc(naive)
    assert converted.tzinfo is timezone.utc
    assert converted.replace(tzinfo=None) == naive


def test_as_utc_converts_aware_inputs_to_utc():
    ist = timezone(timedelta(hours=5, minutes=30))
    converted = as_utc(datetime(2026, 10, 1, 12, 0, 0, tzinfo=ist))
    assert converted.tzinfo is timezone.utc
    assert converted == datetime(2026, 10, 1, 6, 30, 0, tzinfo=timezone.utc)


def test_as_utc_makes_naive_and_aware_comparable():
    naive = datetime(2026, 10, 1, 23, 30, 0)
    aware = datetime(2026, 10, 1, 20, 0, 0, tzinfo=timezone.utc)
    # The raw comparison raises TypeError; on the UTC axis this is simply inverted.
    assert as_utc(naive) > as_utc(aware)
