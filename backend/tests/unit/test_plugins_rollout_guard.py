"""Exercise the plugins CLI against synthetic, aggregate Monitoring responses."""

import json

import pytest

from scripts import guard_eval

CANDIDATE = "plugins-candidate"
INVERSE = "plugins-incumbent"
START = 1795644000
END = START + 1800


def series(revision, status, value, *, end=END):
    return {
        "resource": {
            "type": "cloud_run_revision",
            "labels": {
                "project_id": "based-hardware",
                "location": "us-central1",
                "service_name": "plugins",
                "revision_name": revision,
            },
        },
        "metric": {"type": guard_eval.REQUEST_COUNT, "labels": {"response_code_class": status}},
        "points": [
            {
                "interval": {"startTime": guard_eval.stamp(end - 60), "endTime": guard_eval.stamp(end)},
                "value": {"int64Value": str(value)},
            }
        ],
    }


@pytest.fixture
def run_guard(monkeypatch, capsys):
    monkeypatch.setattr(guard_eval.time, "time", lambda: END + 600)

    def run(responses, *, absolute=False):
        responses = iter(responses)
        calls = []

        def request(self, url, params):
            calls.append((url, dict(params), self.reader))
            return next(responses)

        monkeypatch.setattr(guard_eval.Telemetry, "request", request)
        args = [
            "--service",
            "plugins",
            "--candidate",
            CANDIDATE,
            "--inverse",
            INVERSE,
            "--window",
            f"{guard_eval.stamp(START)}/{guard_eval.stamp(END)}",
        ]
        code = guard_eval.main([*args, "--absolute"] if absolute else args)
        return code, json.loads(capsys.readouterr().out), calls

    return run


@pytest.mark.parametrize(
    "candidate_total,candidate_5xx,inverse_total,inverse_5xx,code,verdict",
    [
        (1900, 19, 100, 1, 0, "PASS"),  # 95/5 with exactly 100 donor requests
        (1900, 0, 99, 0, 4, "INSUFFICIENT_DATA"),
        (0, 0, 69, 0, 4, "INSUFFICIENT_DATA"),
        (1900, 0, 0, 0, 3, "NO_COMPARATOR"),
        (1900, 20, 0, 0, 1, "TRIP"),  # Candidate cap stands on its own
        (2000, 20, 2000, 2, 1, "TRIP"),  # Relative trip at the cap boundary
    ],
)
def test_comparative_window(run_guard, candidate_total, candidate_5xx, inverse_total, inverse_5xx, code, verdict):
    candidate_rows = []
    inverse_rows = []
    if candidate_total:
        candidate_rows.append(series(CANDIDATE, "2xx", candidate_total - candidate_5xx))
    if candidate_5xx:
        candidate_rows.append(series(CANDIDATE, "5xx", candidate_5xx))
    if inverse_total:
        inverse_rows.append(series(INVERSE, "2xx", inverse_total - inverse_5xx))
    if inverse_5xx:
        inverse_rows.append(series(INVERSE, "5xx", inverse_5xx))
    actual, receipt, calls = run_guard([{"timeSeries": candidate_rows}, {"timeSeries": inverse_rows}])
    assert (actual, receipt["verdict"]) == (code, verdict)
    assert receipt["mode"] == "comparative"
    assert receipt["checks"]["service"]["inverse"]["requests"] == inverse_total
    assert len(calls) == 2
    assert calls[0][2] is calls[1][2]
    for (url, params, _), revision in zip(calls, (CANDIDATE, INVERSE)):
        assert url.endswith("/v3/projects/based-hardware/timeSeries")
        assert params["filter"].split(" AND ")[-1] == f'resource.labels.revision_name = "{revision}"'
        assert " OR " not in params["filter"]
        assert params["interval.startTime"] == guard_eval.stamp(START)
        assert params["interval.endTime"] == guard_eval.stamp(END)


@pytest.mark.parametrize("total,errors,code", [(100, 1, 0), (100, 2, 1), (99, 0, 4)])
def test_absolute_window_reads_only_candidate(run_guard, total, errors, code):
    actual, receipt, calls = run_guard(
        [{"timeSeries": [series(CANDIDATE, "2xx", total - errors), series(CANDIDATE, "5xx", errors)]}],
        absolute=True,
    )
    assert actual == code
    assert receipt["mode"] == "absolute"
    assert receipt["inverse"] == INVERSE
    assert list(receipt["checks"]) == ["absolute"]
    assert len(calls) == 1
    assert INVERSE not in calls[0][1]["filter"]


@pytest.mark.parametrize("revision", [CANDIDATE, INVERSE])
def test_partial_read_on_either_side_holds_even_with_a_candidate_cap_trip(run_guard, revision):
    candidate = {"timeSeries": [series(CANDIDATE, "2xx", 100), series(CANDIDATE, "5xx", 10)]}
    first_pages = [] if revision == CANDIDATE else [candidate]
    partial = {"timeSeries": [series(revision, "2xx", 200)], "nextPageToken": "next"}
    code, receipt, calls = run_guard([*first_pages, partial, {"unreachable": ["region"]}])
    assert code == 4
    assert receipt["checks"] == {}
    assert calls[-1][1]["pageToken"] == "next"
    assert calls[-1][1]["filter"] == calls[-2][1]["filter"]


def test_page_budget_is_shared_across_revisions(monkeypatch, run_guard):
    monkeypatch.setattr(guard_eval, "MONITORING_PAGE_BUDGET", 2)
    code, receipt, calls = run_guard(
        [{"timeSeries": [series(CANDIDATE, "2xx", 100)], "nextPageToken": "candidate-next"}, {}]
    )
    assert code == 4
    assert receipt["checks"] == {}
    assert len(calls) == 2


def test_adjacent_windows_count_shared_boundary_once():
    last_first_hour = series(CANDIDATE, "5xx", 2, end=START)
    telemetry = guard_eval.Telemetry(None, "based-hardware", "us-central1")
    telemetry.request = lambda *_: {"timeSeries": [last_first_hour]}
    assert telemetry.plugins_counts(CANDIDATE, START - 3600, START)["5xx"] == 2
    with pytest.raises(ValueError, match="unexpected Monitoring point"):
        telemetry.plugins_counts(CANDIDATE, START, START + 3600)


@pytest.mark.parametrize(
    "service,duration",
    [("backend", 1800), ("plugins", 3600)],
)
def test_absolute_mode_is_scoped(service, duration):
    with pytest.raises(ValueError, match="absolute mode"):
        guard_eval.read_window(
            service,
            service + "-candidate",
            service + "-incumbent",
            START,
            START + duration,
            absolute=True,
        )
