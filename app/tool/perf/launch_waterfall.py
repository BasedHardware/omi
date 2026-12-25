#!/usr/bin/env python3
"""Cold-start waterfall on an iOS simulator against a synthetic, delayed loopback stack.

Runs the app built from integration_test/perf/launch_waterfall_main.dart: signs a synthetic owner in
once, then relaunches the real main() and prints when the first frame, Home and the first
conversation row appeared, next to every request the launch made. Debug-mode simulator numbers: use
them to compare two builds on one Mac, never as phone timings.

    flutter build ios --simulator --debug --flavor dev \\
      -t integration_test/perf/launch_waterfall_main.dart \\
      --dart-define=OMI_APP_PROFILE=local_dev \\
      --dart-define=OMI_API_BASE_URL=http://127.0.0.1:18781/ \\
      --dart-define=OMI_FIREBASE_AUTH_EMULATOR_PORT=18782
    python3 tool/perf/launch_waterfall.py --device UDID --app build/ios/iphonesimulator/Runner.app \\
      --delays 0,300,2000,offline --runs 5 --out /tmp/launch.json
"""

import argparse
import base64
import http.client
import json
import os
import re
import signal
import statistics
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_PORT, AUTH_PORT, EMULATOR_PORT = 18781, 18782, 18783
BUNDLE = "com.friend-app-with-wearable.ios12.development"
STATE = {"delay": 0.0, "log": [], "t0": 0.0, "rows": [], "offline": False, "mode": "run", "cutover": "allow"}


def custom_token(uid: str) -> str:
    """The Auth emulator accepts an unsigned custom token."""

    def part(value: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    now = int(time.time())
    account = "stub@demo-omi-local.iam.gserviceaccount.com"
    audience = "https://identitytoolkit.googleapis.com/google.identity.identitytoolkit.v1.IdentityToolkit"
    claims = {"uid": uid, "iss": account, "sub": account, "aud": audience, "iat": now, "exp": now + 3600}
    return f"{part({'alg': 'none', 'typ': 'JWT'})}.{part(claims)}."


CUTOVER = {
    "state": "legacy",
    "account_generation": 0,
    "client_action": "none",
    "offline_queue_instruction": "none",
    "product_traffic_allowed": True,
    "legacy_writes_allowed": True,
    "auth_bootstrap_reachable": True,
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    auth = False

    def log_message(self, *_args):
        pass

    def _serve(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        path = self.path.split("?")[0]
        if path == "/__mode":
            return self._raw(200, STATE["mode"].encode(), "text/plain")
        if path == "/__rows":
            STATE["rows"] = json.loads(body)
            return self._send(200, {})
        name = ("AUTH " if self.auth else "") + f"{self.command} {path}"
        STATE["log"].append((round((time.time() - STATE["t0"]) * 1000), name))
        if STATE["offline"]:
            self.close_connection = True
            self.connection.close()
            return None
        time.sleep(STATE["delay"])
        if self.auth:
            upstream = http.client.HTTPConnection("127.0.0.1", EMULATOR_PORT, timeout=60)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "accept-encoding")}
            upstream.request(self.command, self.path, body, headers)
            answer = upstream.getresponse()
            return self._raw(answer.status, answer.read(), answer.getheader("content-type") or "application/json")
        if path == "/v1/auth/local-dev/custom-token":
            return self._send(200, {"custom_token": custom_token("launch-bench")})
        if path == "/v1/account/cutover/control":
            return self._send(200, CUTOVER)
        if path == "/v1/users/deletion-status":
            return self._send(200, {"pending_deletion": False, "grace_period_days": 0, "loss_summary": {}})
        if path == "/v1/conversations":
            first = "offset=0" in self.path or "offset" not in self.path
            return self._send(200, STATE["rows"] if first else [])
        if path in ("/v1/health", "/"):
            return self._send(200, {})
        if path in ("/v2/messages", "/v3/memories"):
            return self._send(200, [])
        return self._send(404, {"detail": "launch stub: no such endpoint"})

    def _send(self, status, body):
        self._raw(status, json.dumps(body).encode(), "application/json")

    def _raw(self, status, data, content_type):
        try:
            self.send_response(status)
            self.send_header("content-type", content_type)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _serve


class AuthHandler(Handler):
    auth = True


def sh(*args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, text=True, **kwargs).stdout


def launch(device: str, seed: bool, limit: float, settle: float = 1) -> dict:
    STATE["mode"] = "seed" if seed else "run"
    STATE["log"], STATE["t0"] = [], time.time()
    child = subprocess.Popen(
        ["xcrun", "simctl", "launch", "--console-pty", "--terminate-running-process", device, BUNDLE],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    marks, lines = {}, []
    timer = threading.Timer(limit, child.terminate)
    timer.start()
    try:
        for line in child.stdout:
            lines.append(line.rstrip())
            hit = re.search(r"LAUNCH_MARK (\w+) (\d+)", line)
            if hit:
                marks[hit[1]] = int(hit[2])
            if "LAUNCH_SEEDED" in line:
                marks["seeded"] = 1
            if "LAUNCH_DONE" in line:
                break
    finally:
        timer.cancel()
        if not seed:
            time.sleep(settle)
        elif marks:
            time.sleep(3)
        child.terminate()
    return {"marks": marks, "requests": list(STATE["log"]), "tail": lines[-40:]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--device", required=True)
    parser.add_argument("--app", required=True)
    parser.add_argument("--delays", default="0,300,2000,offline")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--settle", type=float, default=1, help="seconds to keep recording requests after the last mark")
    parser.add_argument("--shots", help="also save a screenshot this many seconds into one more launch: PREFIX:4,8,12")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    for port, handler in ((API_PORT, Handler), (AUTH_PORT, AuthHandler)):
        server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    work = tempfile.mkdtemp(prefix="omi-launch-")
    with open(os.path.join(work, "firebase.json"), "w", encoding="utf-8") as handle:
        json.dump({"emulators": {"auth": {"port": EMULATOR_PORT, "host": "127.0.0.1"}, "ui": {"enabled": False}}}, handle)
    emulator = subprocess.Popen(
        ["firebase", "emulators:start", "--only", "auth", "--project", "demo-omi-local"],
        cwd=work,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    report = {"device": args.device, "results": []}
    try:
        for _ in range(120):
            try:
                probe = http.client.HTTPConnection("127.0.0.1", EMULATOR_PORT, timeout=1)
                probe.request("GET", "/")
                probe.getresponse()
                break
            except OSError:
                time.sleep(0.5)
        sh("xcrun", "simctl", "install", args.device, args.app)
        seeded = launch(args.device, seed=True, limit=90)
        if "seeded" not in seeded["marks"]:
            raise SystemExit("seeding failed:\n" + "\n".join(seeded["tail"]))
        launch(args.device, seed=False, limit=90)  # the first launch after an install is never counted
        for delay in args.delays.split(","):
            STATE["offline"] = delay == "offline"
            # "stall" accepts every request and never answers: a phone holding a dead connection.
            STATE["delay"] = 0.0 if STATE["offline"] else 3600.0 if delay == "stall" else int(delay) / 1000
            runs = [launch(args.device, seed=False, limit=120, settle=args.settle) for _ in range(args.runs)]
            row = {"delay_ms": delay, "runs": runs}
            for name in ("first_frame", "home", "first_row"):
                seen = [run["marks"][name] for run in runs if name in run["marks"]]
                row[name] = {"median": statistics.median(seen) if seen else None, "all": seen}
            report["results"].append(row)
            if args.shots:
                prefix, times = args.shots.rsplit(":", 1)
                timers = [
                    threading.Timer(float(at), sh, ("xcrun", "simctl", "io", args.device, "screenshot", f"{prefix}-{delay}-{at}s.png"))
                    for at in times.split(",")
                ]
                for timer in timers:
                    timer.start()
                launch(args.device, seed=False, limit=120, settle=args.settle)
                for timer in timers:
                    timer.join()
            print(
                f"delay={delay:>7}  "
                + "  ".join(f"{name}={row[name]['median']} {row[name]['all']}" for name in ("first_frame", "home", "first_row")),
                flush=True,
            )
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=1)
    finally:
        os.killpg(emulator.pid, signal.SIGTERM)
        subprocess.run(["xcrun", "simctl", "terminate", args.device, BUNDLE], check=False, capture_output=True)


if __name__ == "__main__":
    main()
