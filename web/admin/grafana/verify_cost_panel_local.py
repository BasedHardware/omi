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
- the chart title distinguishes ledger unavailability from healthy, gap-only and legacy responses.

With `--shell <chrome-headless-shell>` it also renders the pre-ledger and new
panels on the legacy fixture and records whether the PNGs are pixel-identical,
and, over the DevTools pipe, hovers each help-variable panel (Health, Cost vs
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
              "ptMemo", "devMemo", "modulateModelled", "codingPlansMemo", "engineeringTooling"]
    rows = []
    for i, day in enumerate(DAYS):
        row = {"date": f"{day}T00:00:00Z", "live": 0, "costSource": "ledger", "basisVersion": "2026-11-28.1",
               "gap": None}
        if i == 2:
            row.update({k: None for k in groups + detail + ["variableTotal", "allInTotal", "total", "memoTotal"]})
            row.update(gap="old method (basis 2026-11-06.1)", basisVersion="2026-11-06.1", revenuePerDay=3300)
        else:
            row.update(gcpUsage=900, llm=500, stt=260, feesPinecone=120, otherVariable=None, gcpFixed=1300,
                       saasInfra=200, otherFixed=None, variableTotal=1780, allInTotal=3280, total=3280,
                       memoTotal=420, revenuePerDay=3300, openai=150, anthropic=40, vertexPaygo=310, soniox=200,
                       modulate=60, stripeSubscription=40, pinecone=80, ptMemo=380, devMemo=40,
                       modulateModelled=55, codingPlansMemo=15, engineeringTooling=185)
        rows.append(row)
    return rows


FIXTURES = {"legacy": legacy_rows(), "one": legacy_rows()[:1], "ledger": ledger_rows(), "empty": []}


COST_TITLES = {
    "legacy": "Cost vs revenue",
    "ledger": "Cost vs revenue",
    "no_usable_day": "Cost vs revenue",
    "ledger_unavailable": "Ledger unavailable",
}
LEDGER_STATUS = {
    "ledger": "Settled · Nov 26",
    "no_usable_day": "No usable ledger day",
    "ledger_unavailable": "Ledger unavailable",
}


class Fixtures(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # /<mode>/api/omi/stats/wall/series/health
        request = urlsplit(self.path)
        mode = request.path.strip("/").split("/")[0]
        if mode not in FIXTURES and mode not in LEDGER_STATUS:
            self.send_error(404)
            return
        frames = {"cost": FIXTURES.get(mode, [])}
        if mode in LEDGER_STATUS:
            frames["costSource"] = [{"source": "ledger", "basis": "2026-11-28.1"}]
        if "titleFixture" in parse_qs(request.query):
            frames["variableMarginSource"] = [{
                "text": LEDGER_STATUS.get(mode, "Settled · Nov 26"),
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
            for mode in HELP_MODES:
                (tmp / f"help-{mode}.json").write_text(json.dumps(help_board(mode)))
            run("docker", "cp", str(tmp / "ds.yaml"), f"{NAME}:/etc/grafana/provisioning/datasources/omi.yaml")
            run("docker", "cp", str(tmp / "prov.yaml"), f"{NAME}:/etc/grafana/provisioning/dashboards/omi.yaml")
            run("docker", "exec", NAME, "mkdir", "-p", "/var/lib/grafana/boards")
            run("docker", "cp", str(tmp / "board.json"), f"{NAME}:/var/lib/grafana/boards/board.json")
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
            golden["help_values"], golden["help_rendered"] = {}, {}
            for mode in HELP_MODES:
                uid = help_board(mode)["uid"]
                devtools = DevTools(args.shell)
                try:
                    devtools.open(f"http://127.0.0.1:{GRAFANA_PORT}/d/{uid}/{uid}?orgId=1&kiosk"
                                  f"&from={FROM_MS}&to={TO_MS}&tz=UTC")
                    devtools.wait("document.querySelectorAll('h2').length >= 3", 90)
                    time.sleep(3)
                    if mode != "pre_ledger":
                        golden["help_values"][mode] = devtools.eval(VALUES)
                    golden["help_rendered"][mode] = {title: tooltip_text(devtools, title) for title in HELP_PANELS}
                finally:
                    devtools.close()
            texts = builder.help_texts()
            for mode, which in (("ledger", 0), ("legacy", 1)):
                for name, pair in texts.items():
                    if golden["help_values"][mode].get(name) != pair[which]:
                        raise SystemExit(f"{mode} {name}: Grafana resolved a different text")
            if golden["help_rendered"]["legacy"] != golden["help_rendered"]["pre_ledger"]:
                raise SystemExit("legacy help tooltips differ from the pre-PR panels' tooltips")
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
