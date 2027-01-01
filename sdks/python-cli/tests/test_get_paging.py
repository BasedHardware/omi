"""Developer list budgets must not turn an incomplete lookup into a miss."""

import json

import httpx
import pytest

from omi_cli.main import main

TRUNCATED = {"X-Omi-List-Truncated": "true"}
OTHER = [{"id": "other"}]
TARGET = {"id": "target"}


@pytest.fixture(params=[("memory", "memories", 100, 4900), ("action-item", "action-items", 200, 10000)])
def scan(request, authed_profile, respx_mock, monkeypatch, capsys):
    command, path, size, last = request.param
    monkeypatch.setattr("sys.argv", ["omi", "--json", command, "get", "target"])

    def invoke(pages, offsets, code):
        route = respx_mock.get(f"/v1/dev/user/{path}").mock(
            side_effect=[httpx.Response(200, json=rows, headers=headers) for rows, headers in pages]
        )
        if code:
            with pytest.raises(SystemExit) as exc:
                main()
            assert exc.value.code == code
        else:
            main()
        assert [int(call.request.url.params["offset"]) for call in route.calls] == offsets
        captured = capsys.readouterr()
        if code == 0:
            assert json.loads(captured.out) == TARGET
        else:
            assert not captured.out
            error = json.loads(captured.err)["error"].lower()
            if code == 3:
                assert "incomplete" in error and "retry" in error and "not found" not in error
            else:
                assert "not found" in error

    return invoke, list(range(0, last + 1, size))


def test_found_on_truncated_page(scan):
    lookup, _ = scan
    lookup([([TARGET], TRUNCATED)], [0], 0)


@pytest.mark.parametrize("rows", [[], OTHER])
def test_truncated_without_resume(scan, rows):
    lookup, _ = scan
    lookup([(rows, TRUNCATED)], [0], 3)


def test_partial_page_resumes_at_server_offset(scan):
    headers = {**TRUNCATED, "X-Omi-Has-More": "true", "X-Omi-Next-Offset": "1"}
    lookup, _ = scan
    lookup([(OTHER, headers), ([TARGET], {})], [0, 1], 0)


@pytest.mark.parametrize("following,code", [([TARGET], 0), ([], 5)])
def test_filtered_short_page_with_negative_has_more(scan, following, code):
    lookup, offsets = scan
    lookup([(OTHER, {"X-Omi-Has-More": "false"}), (following, {})], offsets[:2], code)


@pytest.mark.parametrize("resume", [None, "0", "bad", "999"])
def test_unsafe_continuation(scan, resume):
    headers = {"X-Omi-Has-More": "true"}
    if resume is not None:
        headers["X-Omi-Next-Offset"] = resume
    lookup, _ = scan
    lookup([([], headers)], [0], 3)


def test_scan_cap(scan):
    lookup, offsets = scan
    lookup([(OTHER, {})] * len(offsets), offsets, 3)


@pytest.fixture(params=[("memory", "memories"), ("conversation", "conversations"), ("action-item", "action-items")])
def listing(request, authed_profile, respx_mock, monkeypatch, capsys):
    """Run ``omi <command> list --limit 3 --offset 7`` against these pages."""
    command, path = request.param
    monkeypatch.setattr("sys.argv", ["omi", "--json", command, "list", "--limit", "3", "--offset", "7"])

    def invoke(*pages, code=0):
        route = respx_mock.get(f"/v1/dev/user/{path}").mock(
            side_effect=[httpx.Response(200, json=rows, headers=headers) for rows, headers in pages]
        )
        if code:
            with pytest.raises(SystemExit) as exc:
                main()
            assert exc.value.code == code
        else:
            main()
        out, err = capsys.readouterr()
        if code:
            assert "incomplete" in json.loads(err)["error"]
        asked = [call.request.url.params for call in route.calls]
        return json.loads(out) if out else None, [(p.get("cursor"), p["offset"], p["limit"]) for p in asked]

    return invoke


def test_list_continues_a_cut_page_from_the_servers_offset(listing):
    # One hidden row was passed over, so the next position is not the number of rows shown.
    rows, asked = listing((OTHER, {**TRUNCATED, "X-Omi-Next-Offset": "9"}), ([TARGET], {}))
    assert rows == [*OTHER, TARGET]
    assert asked == [(None, "7", "3"), (None, "9", "2")]


def test_list_continues_a_cut_page_from_the_servers_cursor(listing):
    # With a cursor the server counts Next-Offset from the cursor, so it is no position to use.
    rows, asked = listing(
        (OTHER, {**TRUNCATED, "X-Omi-Next-Cursor": "c1"}), (OTHER, {**TRUNCATED, "X-Omi-Next-Offset": "1"}), code=3
    )
    assert rows == OTHER * 2
    assert asked == [(None, "7", "3"), ("c1", "0", "2")]


@pytest.mark.parametrize("resume", [None, "7", "bad", "999999"])
def test_list_prints_what_it_has_and_fails_when_it_cannot_continue(listing, resume):
    headers = {**TRUNCATED, **({"X-Omi-Next-Offset": resume} if resume else {})}
    assert listing((OTHER, headers), code=3) == (OTHER, [(None, "7", "3")])


def test_list_stops_continuing_after_a_few_reads(listing, monkeypatch):
    monkeypatch.setattr("omi_cli.client.MAX_LIST_READS", 2)
    pages = [(OTHER, {**TRUNCATED, "X-Omi-Next-Offset": str(offset)}) for offset in (8, 9, 10)]
    rows, asked = listing(*pages, code=3)
    assert rows == OTHER * 2
    assert len(asked) == 2


def test_list_never_prints_an_unfinished_read_as_no_results(listing):
    assert listing(([], {**TRUNCATED, "X-Omi-Next-Cursor": "c1"}), code=3) == (None, [(None, "7", "3")])


def test_list_asks_once_when_the_page_was_not_cut(listing):
    assert listing((OTHER, {"X-Omi-Has-More": "true", "X-Omi-Next-Offset": "8"})) == (OTHER, [(None, "7", "3")])


def test_a_cut_memory_read_does_not_fail_the_key_check(authed_profile, respx_mock):
    from omi_cli.client import OmiClient

    respx_mock.get("/v1/dev/user/memories").mock(return_value=httpx.Response(200, json=[], headers=TRUNCATED))
    with OmiClient(authed_profile) as client:
        assert client.get("/v1/dev/user/memories", params={"limit": 1}) == []


@pytest.fixture
def flaky(authed_profile, respx_mock, monkeypatch, capsys):
    """Run a command against ``answers`` (a status, or rows and headers); return exit code, output and requests."""
    monkeypatch.setattr("omi_cli.client._retry_wait", lambda _state: 0)

    def invoke(path, argv, answers):
        monkeypatch.setattr("sys.argv", ["omi", "--json", *argv])
        route = respx_mock.get(path).mock(
            side_effect=[
                httpx.Response(answer) if isinstance(answer, int) else httpx.Response(200, json=answer[0], headers=answer[1])
                for answer in answers
            ]
        )
        code = 0
        try:
            main()
        except SystemExit as exc:
            code = exc.code
        out, err = capsys.readouterr()
        return code, json.loads(out) if out else None, err, len(route.calls)

    return invoke


@pytest.mark.parametrize("status,expected", [(503, 3), (429, 4)])
def test_pages_of_a_list_share_their_retries(flaky, status, expected):
    pages = [(OTHER, {**TRUNCATED, "X-Omi-Next-Offset": str(offset)}) for offset in range(1, 6)]
    answers = [answer for page in pages for answer in (status, page)]
    code, rows, err, requests = flaky("/v1/dev/user/memories", ["memory", "list", "--limit", "9"], answers)
    assert (code, rows) == (expected, OTHER * 3)
    assert "incomplete" in json.loads(err)["error"]
    assert requests == 7


def test_pages_of_a_lookup_share_their_retries(flaky):
    answers = [answer for _ in range(50) for answer in (503, (OTHER, {}))]
    code, rows, err, requests = flaky("/v1/dev/user/memories", ["memory", "get", "target"], answers)
    assert (code, rows) == (3, None)
    assert "not found" not in err
    assert requests == 7


def test_a_list_that_cannot_start_is_tried_four_times(flaky):
    code, rows, err, requests = flaky("/v1/dev/user/memories", ["memory", "list"], [503] * 9)
    assert (code, rows, requests) == (3, None, 4)
