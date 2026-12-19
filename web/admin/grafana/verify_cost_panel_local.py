#!/usr/bin/env python3
"""Run the Cost vs revenue panel through real Grafana 13.1.3 + Infinity 4.1.1.

The panel serves two API shapes (SCA-5490): legacy rows (`OMI_TV_COST_SOURCE=
legacy`, the pre-ledger model) and ledger rows. Its selectors are Infinity
backend JSONata, whose behaviour differs from the JavaScript reference (an
empty result is a query error; an array constructor is one row), so this
evaluates them in the real parser against synthetic fixtures (no production
data, no credentials) and records the frames to
`test_fixtures/cost_panel_grafana_frames.json`, which
`test_build_wall_dashboard.py` checks hermetically:

- the pre-ledger panel and the new panel return the same legacy frame, field
  for field and value for value, with nonzero STT, fees and infra in the input;
- the ledger target returns the ledger rows, the other target an empty frame;
- an empty cost frame is no query error for either target;
- the chart title distinguishes ledger unavailability from healthy, gap-only and legacy responses;
- the Variable margin tile returns its two numbers (cash MRR, trial-adjusted)
  in ledger mode, and in legacy mode (no `trialAdjustedMarginPct` in the API)
  the cash number unchanged beside an all-null trial-adjusted field.

With `--shell <chrome-headless-shell>` it also renders the pre-ledger and new
panels on the legacy fixture and records whether the PNGs are pixel-identical,
writes a kiosk screenshot of the Variable margin tile in each mode beside the
ledger Cost vs revenue panel (`--shots DIR`, never committed), and, over the DevTools pipe, hovers each help-variable panel (Health, Cost vs
revenue, Variable margin) in a legacy and a ledger board and records the
description tooltip text Grafana actually shows.

Needs a Docker socket in the calling shell and the grafana/grafana:13.1.3 image.
It refuses to reuse an existing container name and removes only the container
it started. Usage: python3 web/admin/grafana/verify_cost_panel_local.py [--shell PATH]
"""
from __future__ import annotations
import argparse
import copy
import http.server
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_wall_dashboard as builder  # noqa: E402

NAME = "omi-tv-cost-panel-verify"
GRAFANA, INFINITY = "grafana/grafana:13.1.3", "yesoreyeram-infinity-datasource@4.1.1"
API_PORT, GRAFANA_PORT = 3299, 3298
HOST = f"http://host.lima.internal:{API_PORT}"
GOLDEN = HERE / "test_fixtures/cost_panel_grafana_frames.json"
DAYS = [f"2026-11-{d:02d}" for d in range(20, 27)]
FROM_MS, TO_MS = 1794960000000, 1795824000000  # 2026-11-18 .. 2026-11-28 UTC


def legacy_rows():
    """The legacy API's cost rows (wall-series legacy healthFrames shape) with
    nonzero STT (measured, cash and modelled), Stripe fees and non-GCP infra."""
    rows = []
    for i, day in enumerate(DAYS):
        rows.append({"date": f"{day}T00:00:00Z", "live": 0, "gcp": 2100 + i, "vertexLlm": 300, "openai": 150,
                     "anthropic": 40, "stt": 260, "sttSource": "measured", "sttEstimateUsd": None,
                     "sttMeasuredUsd": 180, "sttModulateModelledUsd": 50, "sttCashUsd": 30, "saas": 160,
                     "saasSource": "measured", "saasEstimateUsd": None, "saasMeasuredUsd": 160, "infra": 37,
                     "infraSource": "measured", "infraEstimateUsd": None, "infraMeasuredUsd": 37,
                     "infraFeesCashUsd": None, "estimateStale": 0, "fees": 95, "feesUnavailable": 0,
                     "oneTimeExcluded": None, "total": 2100 + i + 300 + 150 + 40 + 260 + 160 + 37 + 95,
                     "revenuePerDay": 3300})
    return rows


def ledger_rows():
    """Ledger cost rows (lib/wall-ledger.ts ledgerCostFrame shape), one old-method gap day."""
    groups = ["gcpUsage", "llm", "stt", "feesPinecone", "otherVariable", "gcpFixed", "saasInfra", "otherFixed"]
    detail = ["openai", "anthropic", "vertexPaygo", "soniox", "modulate", "stripeSubscription", "pinecone",
              "ptMemo", "devMemo", "modulateModelled", "codingPlansMemo", "replicateMemo", "xaiMemo",
              "anthropicSeatsMemo", "engineeringTooling", "gcpOneTimeMemo"]
    rows = []
    for i, day in enumerate(DAYS):
        row = {"date": f"{day}T00:00:00Z", "live": 0, "costSource": "ledger", "basisVersion": "2026-11-28.1",
               "gap": None}
        if i == 2:
            row.update({k: None for k in groups + detail + ["variableTotal", "allInTotal", "total", "memoTotal",
                                                              "prodSaas", "realProdCogs"]})
            row.update(gap="old method (basis 2026-11-06.1)", basisVersion="2026-11-06.1", revenuePerDay=3300,
                       trialAdjustedRevenuePerDay=3600)
        else:
            row.update(gcpUsage=900, llm=500, stt=260, feesPinecone=120, otherVariable=None, gcpFixed=1300,
                       saasInfra=200, prodSaas=80, otherFixed=None, variableTotal=1780, allInTotal=3280, total=3280,
                       realProdCogs=3360, revenuePerDay=3300, trialAdjustedRevenuePerDay=3600,
                       openai=150, anthropic=40, vertexPaygo=310, soniox=200,
                       modulate=60, stripeSubscription=40, pinecone=80, ptMemo=380, devMemo=40,
                       modulateModelled=55, codingPlansMemo=1.92, engineeringTooling=185,
                       replicateMemo=None if i == 1 else 78.19, xaiMemo=12 if i == 3 else 0,
                       anthropicSeatsMemo=23 if i == 3 else 0,
                       gcpOneTimeMemo=640 if i == 4 else None)
            row["memoTotal"] = round(sum(row[key] or 0 for key in (
                "ptMemo", "devMemo", "codingPlansMemo", "replicateMemo", "xaiMemo", "anthropicSeatsMemo",
                "engineeringTooling", "gcpOneTimeMemo", "prodSaas")), 2)
        rows.append(row)
    return rows


def margin_rows(mode):
    """Variable margin rows: ledger (lib/wall-ledger.ts ledgerVariableMargin,
    with `trialAdjustedMarginPct`), ledger whose newest trial-adjusted value is
    null, and legacy (wall-series legacy healthFrames: no trial field at all)."""
    rows = []
    for i, day in enumerate(DAYS):
        row = {"date": f"{day}T00:00:00Z", "marginPct": 46.0 + 0.5 * i, "live": 0, "costPerMonth": 51000,
               "mrr": 100000, "goalCost": 50000}
        if mode != "margin_legacy":
            row.update(trialAdjustedMarginPct=52.0 + 0.5 * i, allInMarginPct=20.0 + 0.5 * i,
                       dayMarginPct=46.0 + 0.5 * i, dayTrialAdjustedMarginPct=52.0 + 0.5 * i,
                       allInPerMonth=80000, basisVersion="2026-11-28.1", gap=None,
                       profitPerMonth=2200 + 100 * i, grossMarginPct=30.0 + 0.5 * i,
                       # Profit basis 2026-12-18.1 beside the headline.
                       profitPerMonthPrepaidBasis=5200 + 100 * i, grossMarginPctPrepaidBasis=34.0 + 0.5 * i)
        rows.append(row)
    if mode == "margin_ledger_no_trial":
        rows[-1].update(trialAdjustedMarginPct=None, dayTrialAdjustedMarginPct=None,
                        profitPerMonth=None, grossMarginPct=None,
                        profitPerMonthPrepaidBasis=None, grossMarginPctPrepaidBasis=None)
    return rows


MARGIN_SOURCES = {"margin_ledger": "7d settled · Nov 26 · 12-18.1 basis $5.8K/mo 37.0%",
                  "margin_ledger_no_trial": "7d settled · Nov 26",
                  "margin_legacy": "Settled · Nov 26"}


FIXTURES = {"legacy": legacy_rows(), "one": legacy_rows()[:1], "ledger": ledger_rows(), "empty": []}


COST_TITLES = {
    "legacy": "Cost vs revenue",
    "ledger": "Cost vs revenue",
    "no_usable_day": "Cost vs revenue",
    "ledger_unavailable": "Ledger unavailable",
}
LEDGER_STATUS = {
    "ledger": "7d settled · Nov 26",
    "no_usable_day": "No usable ledger day",
    "ledger_unavailable": "Ledger unavailable",
}


class Fixtures(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # /<mode>/api/omi/stats/wall/series/health
        request = urlsplit(self.path)
        mode = request.path.strip("/").split("/")[0]
        if mode not in FIXTURES and mode not in LEDGER_STATUS and mode not in MARGIN_SOURCES:
            self.send_error(404)
            return
        frames = {"cost": FIXTURES.get(mode, [])}
        if mode in MARGIN_SOURCES:
            if mode != "margin_legacy":
                frames["costSource"] = [{"source": "ledger", "basis": "2026-11-28.1"}]
                frames["cost"] = FIXTURES["ledger"]
            frames["variableMargin"] = margin_rows(mode)
            frames["variableMarginSource"] = [{"text": MARGIN_SOURCES[mode], "costTitle": "Cost vs revenue"}]
        if mode in LEDGER_STATUS:
            frames["costSource"] = [{"source": "ledger", "basis": "2026-11-28.1"}]
        if "titleFixture" in parse_qs(request.query):
            frames["variableMarginSource"] = [{
                "text": LEDGER_STATUS.get(mode, "7d settled · Nov 26"),
                "costTitle": COST_TITLES.get(mode, "Cost vs revenue"),
            }]
        body = json.dumps({"name": "health", "frames": frames}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def run(*args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, text=True, **kwargs)


def at_mode(panel, mode, pid):
    p = copy.deepcopy(panel)
    for t in p["targets"]:
        t["url"] = t["url"].replace("http://127.0.0.1:8899", f"{HOST}/{mode}")
    p.pop("timeFrom", None)
    p.pop("hideTimeOverride", None)
    p.update(id=pid, gridPos={"x": 0, "y": 12 * pid, "w": 12, "h": 12})
    return p


def rewrite(value, mode):
    """Point every series URL inside a panel or variable at the fixture `mode`."""
    return json.loads(json.dumps(value).replace("http://127.0.0.1:8899", f"{HOST}/{mode}"))


class DevTools:
    """Chrome DevTools Protocol over --remote-debugging-pipe (fd 3 in, fd 4
    out, NUL-framed JSON): no websocket client or browser library needed."""

    def __init__(self, shell):
        to_browser, self._write = os.pipe()
        self._read, from_browser = os.pipe()

        def fds():
            # Through fresh copies, so a pipe that already sits on 3 or 4 is
            # neither clobbered nor left close-on-exec; dup2 copies inherit.
            inbound, outbound = os.dup(to_browser), os.dup(from_browser)
            os.dup2(inbound, 3)
            os.dup2(outbound, 4)
        self.proc = subprocess.Popen([shell, "--headless", "--disable-gpu", "--hide-scrollbars",
                                      "--remote-debugging-pipe", "--window-size=1920,1080", "about:blank"],
                                     close_fds=False, preexec_fn=fds,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(to_browser)
        os.close(from_browser)
        self._buffer, self._id, self.session = b"", 0, None

    def call(self, method, **params):
        self._id += 1
        message = {"id": self._id, "method": method, "params": params}
        if self.session and not method.startswith("Target."):
            message["sessionId"] = self.session
        os.write(self._write, json.dumps(message).encode() + b"\0")
        while True:
            while b"\0" not in self._buffer:
                chunk = os.read(self._read, 1 << 16)
                if not chunk:
                    raise RuntimeError("browser closed the DevTools pipe")
                self._buffer += chunk
            raw, self._buffer = self._buffer.split(b"\0", 1)
            reply = json.loads(raw)
            if reply.get("id") == self._id:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error']}")
                return reply.get("result", {})

    def open(self, url):
        target = self.call("Target.createTarget", url=url)["targetId"]
        self.session = self.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]

    def eval(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        return result.get("result", {}).get("value")

    def wait(self, expression, seconds=60):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.eval(expression):
                return True
            time.sleep(0.5)
        return False

    def close(self):
        self.proc.kill()
        self.proc.wait()


# The description tooltip of the panel titled `title`: hover the header's
# info icon and read the tooltip Grafana renders.
ICON = """(() => {
  const header = [...document.querySelectorAll('h2')].find(h => h.textContent.trim() === TITLE);
  if (!header) return null;
  const panel = header.closest('section, [data-testid*="panel"]') || header.parentElement.parentElement;
  const icon = [...panel.querySelectorAll('svg, button, [role="button"], [aria-label]')]
    .find(el => /info|description/i.test((el.getAttribute('aria-label') || '') + ' ' +
                                          (el.getAttribute('data-testid') || '') + ' ' + (el.className?.baseVal ?? el.className ?? '')));
  if (!icon) return null;
  const r = icon.getBoundingClientRect();
  return [r.x + r.width / 2, r.y + r.height / 2];
})()"""
TOOLTIP = "(() => { const t = document.querySelector('[role=\"tooltip\"]'); return t ? t.innerText : null; })()"


def tooltip_text(devtools, title):
    point = devtools.eval(ICON.replace("TITLE", json.dumps(title)))
    if not point:
        return None
    devtools.call("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
    devtools.call("Input.dispatchMouseEvent", type="mouseMoved", x=point[0], y=point[1])
    devtools.wait(TOOLTIP, 10)
    text = devtools.eval(TOOLTIP)
    devtools.call("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
    return text


def title_fixture(variable):
    """Keep the historical help-text fixture payloads unchanged."""
    variable["query"]["infinityQuery"]["url"] += "?titleFixture=1"
    return variable


HELP_PANELS = {"Health": "healthHelp", "Cost vs revenue": "costHelp", "Variable margin": "marginHelp"}


def gmp_uptime_source(text):
    """The pinned pre-ledger text with the uptime sidecar's current source."""
    return text and text.replace("read from in-cluster Prometheus by the board's own sidecar",
                                 "read from Google Managed Service for Prometheus (GMP) by the board's own sidecar")


VALUES = """(() => {
  const vars = window.__grafanaSceneContext?.state?.$variables?.state?.variables || [];
  return Object.fromEntries(vars.map(v => [v.state.name, v.state.value]));
})()"""


def help_board(mode):
    """The live board's help variables and the three panels they describe;
    mode "pre_ledger" is the pinned pre-PR panels, descriptions hard-coded."""
    if mode == "pre_ledger":
        pinned = json.loads((HERE / "test_fixtures/pre_ledger_panels.json").read_text())["panels"]
        panels, variables = [rewrite(dict(pinned[t]), "legacy") for t in HELP_PANELS], []
    else:
        wall = builder.build_wall_board()
        descriptions = {f"${{{name}}}" for name in HELP_PANELS.values()}
        panels = [rewrite(dict(p), mode) for p in wall["panels"] if p["description"] in descriptions]
        variables = rewrite(wall["templating"]["list"], mode)
        title_fixture(next(v for v in variables if v["name"] == "costTitle"))
    for i, p in enumerate(panels):
        p.update(id=i + 1, gridPos={"x": 8 * i, "y": 0, "w": 8, "h": 10})
    uid = f"help-{mode.replace('_', '-')}"
    return {"uid": uid, "title": uid, "schemaVersion": 39, "timezone": "utc",
            "panels": panels, "templating": {"list": variables},
            "time": {"from": "2026-11-18T00:00:00Z", "to": "2026-11-28T00:00:00Z"}}


HELP_MODES = ("pre_ledger", "legacy", "ledger")


def margin_board():
    """The Variable margin tile and its source line at their wall size (5 × 3
    and 5 × 1), one column per mode, beside the ledger Cost vs revenue panel at
    its wall size (4 × 12), for the kiosk screenshot."""
    from build_wall_dashboard import GEOMETRY, STAT_H
    _, w = GEOMETRY["Revenue"]
    _, cost_w = GEOMETRY["Health"]
    panels = []
    for i, mode in enumerate(MARGIN_SOURCES):
        for panel, y, h in ((builder.variable_margin_stat(), 0, STAT_H), (builder.margin_source_line(), STAT_H, 1)):
            p = rewrite(panel, mode)
            p.pop("timeFrom", None)
            p.pop("hideTimeOverride", None)
            p.update(gridPos={"x": w * i, "y": y, "w": w, "h": h})
            panels.append(p)
    cost = rewrite(dict(builder.cost_vs_revenue(), title="Cost vs revenue · ledger"), "margin_ledger")
    cost.update(gridPos={"x": w * len(MARGIN_SOURCES), "y": 0, "w": cost_w, "h": 12})
    cost.pop("timeFrom", None)
    cost.pop("hideTimeOverride", None)
    panels.append(cost)
    for i, p in enumerate(panels):
        p["id"] = i + 1
    return {"uid": "margin-verify", "title": "margin-verify", "schemaVersion": 39, "timezone": "utc",
            "panels": panels, "time": {"from": "2026-11-18T00:00:00Z", "to": "2026-11-28T00:00:00Z"}}


def query(panel):
    body = {"queries": [dict(t, datasource={"uid": "omi-admin-api"}) for t in panel["targets"]],
            "from": str(FROM_MS), "to": str(TO_MS)}
    req = urllib.request.Request(f"http://127.0.0.1:{GRAFANA_PORT}/api/ds/query", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    try:
        res = json.load(urllib.request.urlopen(req))
    except urllib.error.HTTPError as error:
        res = json.load(error)
    out = {}
    for ref, r in sorted(res["results"].items()):
        frames = []
        for f in r.get("frames", []):
            names = [x.get("config", {}).get("displayNameFromDS") or x["name"] for x in f["schema"]["fields"]]
            values = f.get("data", {}).get("values", [])
            frames.append({name: column for name, column in zip(names, values)})
        out[ref] = {"error": r.get("error"), "frames": frames}
    return out


def pixels(path):
    data, i, idat, size = Path(path).read_bytes(), 8, b"", None
    while i < len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        kind, chunk = data[i + 4:i + 8], data[i + 8:i + 8 + n]
        if kind == b"IHDR":
            size = struct.unpack(">II", chunk[:8])
        if kind == b"IDAT":
            idat += chunk
        i += 12 + n
    return size, zlib.decompress(idat)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--shell", help="chrome-headless-shell binary: legacy render and help-text checks")
    parser.add_argument("--keep", action="store_true", help="leave the container running (debugging)")
    parser.add_argument("--shots", help="directory for the Variable margin kiosk screenshot (with --shell)")
    args = parser.parse_args()
    fixtures = json.loads((HERE / "test_fixtures/pre_ledger_panels.json").read_text())
    pre, new = fixtures["panels"]["Cost vs revenue"], builder.cost_vs_revenue()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", API_PORT), Fixtures)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run("docker", "run", "-d", "--name", NAME, "--label", "com.omi.task=omi-tv-cost-panel-verify",
        "-p", f"127.0.0.1:{GRAFANA_PORT}:3000", "-e", f"GF_PLUGINS_PREINSTALL={INFINITY}",
        "-e", "GF_AUTH_ANONYMOUS_ENABLED=true", "-e", "GF_AUTH_ANONYMOUS_ORG_ROLE=Admin",
        "-e", "GF_AUTH_DISABLE_LOGIN_FORM=true", GRAFANA)
    try:
        modes = list(FIXTURES)
        # The standalone frame/parity board has no template variables.
        standalone = dict(new, title="Cost vs revenue")
        panels = [at_mode(pre, "legacy", 1), at_mode(standalone, "legacy", 2)] + [
            at_mode(new, mode, 3 + i) for i, mode in enumerate(modes)]
        board = {"uid": "cost-verify", "title": "cost-verify", "schemaVersion": 39, "timezone": "utc",
                 "panels": panels, "time": {"from": "2026-11-18T00:00:00Z", "to": "2026-11-28T00:00:00Z"}}
        with tempfile.TemporaryDirectory(prefix="omi-cost-verify-") as directory:
            tmp = Path(directory)
            (tmp / "ds.yaml").write_text(
                "apiVersion: 1\ndatasources:\n  - name: Omi admin API\n    uid: omi-admin-api\n"
                "    type: yesoreyeram-infinity-datasource\n    access: proxy\n"
                f"    jsonData:\n      allowedHosts: [{HOST}]\n")
            (tmp / "prov.yaml").write_text(
                "apiVersion: 1\nproviders:\n  - name: cost-verify\n    type: file\n"
                "    options:\n      path: /var/lib/grafana/boards\n")
            (tmp / "board.json").write_text(json.dumps(board))
            (tmp / "margin.json").write_text(json.dumps(margin_board()))
            for mode in HELP_MODES:
                (tmp / f"help-{mode}.json").write_text(json.dumps(help_board(mode)))
            run("docker", "cp", str(tmp / "ds.yaml"), f"{NAME}:/etc/grafana/provisioning/datasources/omi.yaml")
            run("docker", "cp", str(tmp / "prov.yaml"), f"{NAME}:/etc/grafana/provisioning/dashboards/omi.yaml")
            run("docker", "exec", NAME, "mkdir", "-p", "/var/lib/grafana/boards")
            run("docker", "cp", str(tmp / "board.json"), f"{NAME}:/var/lib/grafana/boards/board.json")
            run("docker", "cp", str(tmp / "margin.json"), f"{NAME}:/var/lib/grafana/boards/margin.json")
            for mode in HELP_MODES:
                run("docker", "cp", str(tmp / f"help-{mode}.json"), f"{NAME}:/var/lib/grafana/boards/help-{mode}.json")
        run("docker", "restart", NAME)
        deadline = time.monotonic() + 300
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{GRAFANA_PORT}/api/dashboards/uid/cost-verify")
                urllib.request.urlopen(
                    f"http://127.0.0.1:{GRAFANA_PORT}/api/plugins/yesoreyeram-infinity-datasource/settings")
                break
            except (urllib.error.URLError, ConnectionError):
                if time.monotonic() > deadline:
                    raise SystemExit("Grafana or the Infinity plugin did not come up in 300 s")
                time.sleep(3)
        for mode, expected in COST_TITLES.items():
            variable = title_fixture(rewrite(builder.cost_title_variable(), mode))
            target = variable["query"]["infinityQuery"]
            result = query({"targets": [target]})[target["refId"]]
            if result != {"error": None, "frames": [{"text": [expected]}]}:
                raise SystemExit(f"{mode}: unexpected cost title result: {result}")

        golden = {
            "generated_by": "web/admin/grafana/verify_cost_panel_local.py",
            "grafana": GRAFANA, "infinity": INFINITY,
            "selectors": {"pre_ledger": pre["targets"][0]["root_selector"],
                          "legacy": new["targets"][0]["root_selector"],
                          "ledger": new["targets"][1]["root_selector"]},
            "transformations": new["transformations"],
            "input": FIXTURES,
            "pre_ledger_panel": {"legacy": query(panels[0])},
            "panel": {mode: query(panels[2 + i]) for i, mode in enumerate(modes)},
            "margin_tile": {mode: query(rewrite(builder.variable_margin_stat(), mode)) for mode in MARGIN_SOURCES},
        }
        if args.shell:
            shots = []
            for pid in (1, 2):
                out = Path(tempfile.gettempdir()) / f"{NAME}-{pid}.png"
                subprocess.run([args.shell, "--headless", "--disable-gpu", "--hide-scrollbars",
                                "--window-size=900,560", "--virtual-time-budget=20000",
                                "--run-all-compositor-stages-before-draw", f"--screenshot={out}",
                                f"http://127.0.0.1:{GRAFANA_PORT}/d-solo/cost-verify/cost-verify?orgId=1&panelId={pid}"
                                f"&from={FROM_MS}&to={TO_MS}&tz=UTC&theme=dark"], check=True, capture_output=True)
                shots.append(out)
            golden["legacy_render_pixel_identical"] = pixels(shots[0]) == pixels(shots[1])
            shots_dir = Path(args.shots or tempfile.gettempdir())
            shots_dir.mkdir(parents=True, exist_ok=True)
            for theme, name in (("dark", "omi-tv-variable-margin-modes.png"),
                                ("light", "omi-tv-variable-margin-modes-light.png")):
                out = shots_dir / name
                subprocess.run([args.shell, "--headless", "--disable-gpu", "--hide-scrollbars",
                                "--window-size=1920,1080", "--virtual-time-budget=20000",
                                "--run-all-compositor-stages-before-draw", f"--screenshot={out}",
                                f"http://127.0.0.1:{GRAFANA_PORT}/d/margin-verify/margin-verify?orgId=1&kiosk"
                                f"&from={FROM_MS}&to={TO_MS}&tz=UTC&theme={theme}"], check=True, capture_output=True)
                print(f"wrote {out}")
            golden["help_values"], golden["help_rendered"] = {}, {}
            for mode in HELP_MODES:
                uid = help_board(mode)["uid"]
                names = json.dumps(list(HELP_PANELS.values()))
                resolved = f"(() => {{ const v = {VALUES}; return {names}.every(n => v[n]); }})()"
                # A help variable is queried once per page load and a load can
                # miss it (seen on a busy VM): reopen until every one resolves.
                for attempt in range(3):
                    devtools = DevTools(args.shell)
                    devtools.open(f"http://127.0.0.1:{GRAFANA_PORT}/d/{uid}/{uid}?orgId=1&kiosk"
                                  f"&from={FROM_MS}&to={TO_MS}&tz=UTC")
                    devtools.wait("document.querySelectorAll('h2').length >= 3", 90)
                    if mode == "pre_ledger" or devtools.wait(resolved, 30) or attempt == 2:
                        break
                    devtools.close()
                try:
                    time.sleep(3)
                    if mode != "pre_ledger":
                        golden["help_values"][mode] = devtools.eval(VALUES)
                    golden["help_rendered"][mode] = {title: tooltip_text(devtools, title) for title in HELP_PANELS}
                finally:
                    devtools.close()
            texts = builder.help_texts()
            for mode, which in (("ledger", 0), ("legacy", 1)):
                for name, pair in texts.items():
                    got = golden["help_values"][mode].get(name)
                    if got != pair[which]:
                        at = next((i for i, (a, b) in enumerate(zip(got or "", pair[which])) if a != b),
                                  min(len(got or ""), len(pair[which])))
                        raise SystemExit(f"{mode} {name}: Grafana resolved a different text at character {at}: "
                                         f"{(got or '')[max(at - 40, 0):at + 40]!r} vs {pair[which][max(at - 40, 0):at + 40]!r}")
            # The pinned pre-ledger Health text predates the uptime sidecar's
            # move to GMP; that one sentence is the only allowed difference
            # (the same normalization as test_build_wall_dashboard.py).
            pre_rendered = {t: gmp_uptime_source(v) for t, v in golden["help_rendered"]["pre_ledger"].items()}
            if golden["help_rendered"]["legacy"] != pre_rendered:
                differ = {t: (golden["help_rendered"]["legacy"].get(t), pre_rendered.get(t))
                          for t in HELP_PANELS
                          if golden["help_rendered"]["legacy"].get(t) != pre_rendered.get(t)}
                raise SystemExit(f"legacy help tooltips differ from the pre-PR panels' tooltips: {differ}")
            if not all(golden["help_rendered"]["ledger"].values()):
                raise SystemExit("a ledger help tooltip rendered empty")
        GOLDEN.write_text(json.dumps(golden, indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {GOLDEN.relative_to(HERE.parent.parent.parent)}")
    finally:
        server.shutdown()
        if not args.keep:
            subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)


if __name__ == "__main__":
    main()
