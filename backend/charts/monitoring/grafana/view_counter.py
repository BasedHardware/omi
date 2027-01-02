"""Count Grafana dashboard views from the view-proxy sidecar's loopback datagrams.

Each datagram carries only a namespace, a dashboard uid and a caller class. Anything
that fails the strict pattern is dropped, and no datagram is ever logged.

kube-prometheus-stack/prod_omi_monitoring_values.yaml embeds this file in a ConfigMap
that Helm templates, so it must not contain a double opening brace.
"""

import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CALLERS = ("renderer", "api", "embed", "kiosk", "automation", "browser", "other")
VIEW = re.compile(
    rb"<[0-9]{1,3}>[A-Za-z]{3} [ 0-9]{2} [0-9:]{8} v: "
    rb"(default|org-[1-9][0-9]{0,5}) ([A-Za-z0-9_-]{1,64}) (" + "|".join(CALLERS).encode() + rb")"
)
MAX_SERIES = 1000
# increase() cannot see a series that is born at 1, so a new one reads 0 for two 60s scrapes.
ZERO_SECONDS = 150


class ViewCounter:
    def __init__(self):
        self.lock = threading.Lock()
        self.views = {}  # (uid, org, caller_type) -> [first seen, count]

    def record(self, datagram, now):
        match = VIEW.fullmatch(datagram)
        if not match:
            return
        namespace, uid, caller = (part.decode("ascii") for part in match.groups())
        key = (uid, "1" if namespace == "default" else namespace.removeprefix("org-"), caller)
        with self.lock:
            # Keep room for one overflow series per caller, so MAX_SERIES is a hard cap.
            if key not in self.views and len(self.views) >= MAX_SERIES - len(CALLERS):
                key = ("_overflow", "0", caller)
            self.views.setdefault(key, [now, 0])[1] += 1

    def render(self, now):
        lines = [
            "# HELP omi_grafana_dashboard_views_total Dashboard definitions served to a caller.",
            "# TYPE omi_grafana_dashboard_views_total counter",
        ]
        with self.lock:
            for (uid, org, caller), (born, count) in sorted(self.views.items()):
                shown = count if now - born >= ZERO_SECONDS else 0
                labels = f'uid="{uid}",org="{org}",caller_type="{caller}"'
                lines.append("omi_grafana_dashboard_views_total{" + labels + "} " + str(shown))
        return ("\n".join(lines) + "\n").encode()


class Handler(BaseHTTPRequestHandler):
    counter = ViewCounter()
    timeout = 5

    def log_message(self, *_args):
        pass

    def do_GET(self):
        found = self.path == "/metrics"
        body = self.counter.render(time.monotonic()) if found else b""
        self.send_response(200 if found else 404)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener.bind(("127.0.0.1", 5514))
    server = ThreadingHTTPServer(("0.0.0.0", 9464), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # The listener owns the main thread: if it fails, the container restarts.
    while True:
        Handler.counter.record(listener.recv(512), time.monotonic())
