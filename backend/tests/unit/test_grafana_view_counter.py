"""The view counter publishes allowlisted labels only, with a hard series cap.

Every test runs the checked-in script and the copy the prod chart deploys.
"""

import threading
import types
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from charts.monitoring.grafana import view_counter
from charts.monitoring.grafana.view_counter import CALLERS, MAX_SERIES, ZERO_SECONDS

VALUES = Path(__file__).resolve().parents[2] / "charts/monitoring/kube-prometheus-stack/prod_omi_monitoring_values.yaml"

PREFIX = b"<190>Jan  2 02:27:05 v: "


@pytest.fixture(scope="module", params=["checked-in", "deployed"])
def script(request):
    if request.param == "checked-in":
        return view_counter
    with VALUES.open() as values:
        manifest = yaml.safe_load(values)["extraManifests"]["grafanaViewTrackingConfig"]
    deployed = types.ModuleType("deployed_view_counter")
    exec(manifest["data"]["view_counter.py"], deployed.__dict__)
    return deployed


def samples(counter, now):
    lines = counter.render(now).decode().splitlines()
    return dict(line.rsplit(" ", 1) for line in lines if not line.startswith("#"))


def series(uid, org, caller):
    return f'omi_grafana_dashboard_views_total{{uid="{uid}",org="{org}",caller_type="{caller}"}}'


@pytest.mark.parametrize("caller", CALLERS)
def test_counts_each_caller_class_and_maps_namespace_to_org(script, caller):
    counter = script.ViewCounter()
    for body in (b"default board_A-1 ", b"default board_A-1 ", b"org-27 board_A-1 "):
        counter.record(PREFIX + body + caller.encode(), now=0)
    assert samples(counter, ZERO_SECONDS) == {
        series("board_A-1", "1", caller): "2",
        series("board_A-1", "27", caller): "1",
    }


@pytest.mark.parametrize(
    "body",
    [
        b"default board stranger",
        b"default board browser extra",
        b"default board browser\n",
        b"default  browser",
        b"default " + b"a" * 65 + b" browser",
        b"default board?auth_token=secret browser",
        b'default board"} browser',
        "default b\u00f6ard browser".encode(),
        b"org-0 board browser",
        b"org-1234567 board browser",
        b"stacks-1 board browser",
        b"",
    ],
)
def test_drops_anything_outside_the_allowlist_without_logging_it(script, body, capfd):
    counter = script.ViewCounter()
    counter.record(PREFIX + body, now=0)
    counter.record(b"GET /?auth_token=secret " + PREFIX + b"default board browser", now=0)
    assert samples(counter, ZERO_SECONDS) == {}
    assert capfd.readouterr() == ("", "")


def test_new_series_reads_zero_until_two_scrapes_have_seen_it(script):
    counter = script.ViewCounter()
    counter.record(PREFIX + b"default board browser", now=1000)
    name = series("board", "1", "browser")
    assert samples(counter, 1000) == {name: "0"}
    assert samples(counter, 1000 + 2 * 60) == {name: "0"}
    assert samples(counter, 1000 + ZERO_SECONDS) == {name: "1"}


def test_series_cap_holds_and_extra_dashboards_share_the_overflow_series(script):
    counter = script.ViewCounter()
    for index in range(MAX_SERIES + 50):
        for caller in CALLERS:
            counter.record(PREFIX + b"default uid-%d " % index + caller.encode(), now=0)
    before = samples(counter, ZERO_SECONDS)
    assert len(before) == MAX_SERIES
    assert sum(map(int, before.values())) == (MAX_SERIES + 50) * len(CALLERS)
    assert {series("_overflow", "0", caller) for caller in CALLERS} <= set(before)
    # A dashboard admitted before the cap keeps its own series.
    counter.record(PREFIX + b"default uid-0 browser", now=0)
    assert samples(counter, ZERO_SECONDS)[series("uid-0", "1", "browser")] == "2"


def test_metrics_endpoint_serves_only_metrics_and_logs_no_request(script, monkeypatch, capfd):
    monkeypatch.setattr(script.Handler, "counter", script.ViewCounter())
    script.Handler.counter.record(PREFIX + b"default board browser", now=0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), script.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        replies = []
        for path in ("/metrics", "/?auth_token=secret"):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            connection.request("GET", path)
            response = connection.getresponse()
            replies.append((response.status, response.read()))
            connection.close()
    finally:
        server.shutdown()
        server.server_close()
    assert replies[0][0] == 200 and series("board", "1", "browser").encode() in replies[0][1]
    assert replies[1] == (404, b"")
    assert capfd.readouterr() == ("", "")
