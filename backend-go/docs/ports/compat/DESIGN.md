# Released-client compatibility

The unit follows backend/routers/episodes.py, pendant_journal.py and legacy_referral_links.py.
Home remains in Python. Episode identifiers are opaque strings. Only the public referral redirect
can mount read-only. Its target is constant and the code is never logged or interpolated.

## Implicit state

Episode calls use the live poll adapter's beta marker and v3 admission for the endpoint counter.
They never refresh the v3 capability marker. Admission can read rollout membership and cached
Redis markers. It affects only the metric. The two POST routes share the episodes:write window.
Journal probes share one per-owner Redis counter across methods, with a fixed limit of 240 per
minute. They never read journal data. Authenticated routes use the ordinary deletion and activity hooks.

## Crash and race table

| Boundary | Effect of failure or retry |
| --- | --- |
| Beta refresh | The process memo suppresses repeated writes for an hour. A failed SET releases the claim. Concurrent replicas can refresh the same 14-day marker. |
| Metering | A process exit can lose a metric sample. No episode state changes. |
| Redis increment | The atomic script increments and sets expiry together. A retry spends another slot. Journal outages return 503 and episode writes fail open. |
| Redirect | Retrying always yields the same empty 302 with the login location. |

## Python recordings

Use the port_goldens recorder from backend with a loopback Firestore emulator and the
cmd/apidreplay/testdata/compat directory. For the referral case the HTTPX client must have
`follow_redirects=False` on the request. The default follows the login URL and records a
different response. The following command applies that transport option in the isolated
recorder child while leaving the FastAPI app and all comparisons unchanged.

```bash
PYTHONPATH=../backend-go .venv/bin/python -c '
import json, runpy, subprocess
from pathlib import Path

run = subprocess.run
def launch(cmd, *args, **kwargs):
    if isinstance(cmd, list) and cmd[1:4] == ["-m", "parity.port_goldens", "_case"]:
        case = json.loads(Path(cmd[4]).read_text())
        if case["when"]["path"].startswith("/r/"):
            setup = """
import httpx, runpy
request = httpx.Client.request
def send(self, *args, **kwargs):
    kwargs["follow_redirects"] = False
    return request(self, *args, **kwargs)
httpx.Client.request = send
runpy.run_module("parity.port_goldens", run_name="__main__")
"""
            cmd = [cmd[0], "-c", setup, *cmd[3:]]
    return run(cmd, *args, **kwargs)

subprocess.run = launch
runpy.run_module("parity.port_goldens", run_name="__main__")
' record --unit compat --dir ../backend-go/cmd/apidreplay/testdata/compat
```
