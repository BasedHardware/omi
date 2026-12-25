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


@pytest.mark.parametrize("command,path", [("memory", "memories"), ("conversation", "conversations")])
@pytest.mark.parametrize("headers,code", [(TRUNCATED, 3), ({}, 0)])
def test_list_does_not_print_an_unfinished_read_as_no_results(
    authed_profile, respx_mock, monkeypatch, capsys, command, path, headers, code
):
    monkeypatch.setattr("sys.argv", ["omi", "--json", command, "list"])
    respx_mock.get(f"/v1/dev/user/{path}").mock(return_value=httpx.Response(200, json=[], headers=headers))
    if code:
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == code
        assert not capsys.readouterr().out
    else:
        main()
        assert json.loads(capsys.readouterr().out) == []
