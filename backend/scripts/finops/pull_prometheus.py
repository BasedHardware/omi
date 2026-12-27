#!/usr/bin/env python3
"""VAD-gated audio hours actually forwarded to the cloud STT vendors, per usage day.

`omi_vad_gate_audio_seconds_total{outcome="sent"}` is the measured quantity of vendor
STT volume behind the `stt_vendor_*` MODELLED component -- it is never presented as
measured. `omi_live_stt_audio_seconds_total{provider}` adds the per-provider VAD
speech seconds (the modulate series feeds pull_modulate_modelled.py); Soniox exact
daily dollars come from the org-balance snapshots instead (pull_vendor_balance.py).

Read through the Grafana datasource proxy on monitor.omi.me (kubectl port-forward is denied
to the read-only identity). Token from ~/.hermes/skills/devops/omi-prometheus/references/.env;
never printed. Output shape matches what assemble_unit_cost.py expects:
  daily.d_vad_gate_audio_seconds.result.data.result[].values -> [ts, seconds]
with the bucket at time T carrying increase(...[1d]) over (T-1d, T], i.e. usage day T-1.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import auth_http  # noqa: E402

ENV = pathlib.Path.home() / ".hermes/skills/devops/omi-prometheus/references/.env"

DAILY = {
    "d_vad_gate_audio_seconds": 'sum by (outcome, mode) (increase(omi_vad_gate_audio_seconds_total[1d]))',
    "d_live_stt_accepted": "sum by (provider) (increase(omi_live_stt_accepted_total[1d]))",
    # VAD speech seconds flushed per backend provider (speech sent, not wall-clock);
    # the modulate series feeds the modelled vendor line (pull_modulate_modelled.py).
    "d_live_stt_audio_seconds": "sum by (provider) (increase(omi_live_stt_audio_seconds_total[1d]))",
    "d_parakeet_audio_duration_sum": "sum (increase(parakeet_audio_duration_seconds_sum[1d]))",
    "d_modulate_rest_audio_seconds": 'sum by (endpoint, outcome) (increase(omi_prerecorded_vendor_audio_seconds_total{provider="modulate",cluster!="__run__"}[1d]))',
    # Local GKE Pinecone read units (disjoint from Cloud Run cluster="__run__" in GMP_DAILY).
    # Bucket at T is usage day T-1.
    "d_pinecone_read_units": 'sum(increase(omi_pinecone_read_units_total{cluster!="__run__"}[1d]))',
}

GMP_DAILY = {
    "d_gmp_modulate_rest_audio_seconds": 'sum by (namespace, endpoint, outcome) (increase(omi_prerecorded_vendor_audio_seconds_total{project_id="based-hardware",cluster="__run__",job="omi-cloud-run-application-metrics",provider="modulate"}[1d]))',
    # Cloud Run Pinecone read units live in GMP only (backend/docs/runbooks/pinecone-query-metering.md).
    # Pulled from the 1st of `end`'s month through `end` (<=31 daily points) so every open-month day
    # retains measured RU pricing on daily runs without reverting to interim invoice carry.
    "d_gmp_pinecone_read_units": 'sum(increase(omi_pinecone_read_units_total{project_id="based-hardware",cluster="__run__"}[1d]))',
}

PINECONE_OPEN_MONTH_SERIES = frozenset({"d_pinecone_read_units", "d_gmp_pinecone_read_units"})


def datasource_url(root: str, uid: str) -> str:
    return root.rstrip("/") + "/api/datasources/proxy/uid/" + uid + "/api/v1"


def load_env() -> tuple[str, str]:
    if os.environ.get("FINOPS_AUTH") == "cloudrun":
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        from cloudrun import secret

        ep = os.environ.get("OMI_PROMETHEUS_ENDPOINT", "https://monitor.omi.me").rstrip("/")
        return ep, secret("prometheus")
    for line in ENV.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k, v)
    ep = os.environ.get("OMI_PROMETHEUS_ENDPOINT", "https://monitor.omi.me").rstrip("/")
    return ep, os.environ["OMI_PROMETHEUS_TOKEN"]


def call(base: str, tok: str, api: str, params) -> dict:
    url = f"{base}/{api}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok})
    try:
        with auth_http.open_authenticated(request, timeout=300) as response:
            return json.loads(response.read().decode())
    except auth_http.RedirectRefused:
        raise RuntimeError("prometheus redirect refused") from None
    except urllib.error.HTTPError as error:
        return {"status": "error", "error": "prometheus HTTP %d" % error.code}
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return {"status": "error", "error": "prometheus transport/JSON failure"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, help="first usage day, inclusive")
    ap.add_argument("--end", required=True, help="last usage day, inclusive")
    ap.add_argument("--raw", required=True)
    a = ap.parse_args()
    root, tok = load_env()
    # evaluation points are one day AFTER each usage day: increase(...[1d]) at T covers day T-1
    t0 = dt.datetime.fromisoformat(a.start).replace(tzinfo=dt.timezone.utc) + dt.timedelta(days=1)
    t1 = dt.datetime.fromisoformat(a.end).replace(tzinfo=dt.timezone.utc) + dt.timedelta(days=1)
    # Mercury can rewrite 61 days. Include the full first month for invoice weights.
    earliest = dt.date.fromisoformat(a.end) - dt.timedelta(days=60)
    open_month_start = min(a.start, earliest.replace(day=1).isoformat())
    t0_pinecone = dt.datetime.fromisoformat(open_month_start).replace(tzinfo=dt.timezone.utc) + dt.timedelta(days=1)
    out = {
        "window": {"start": a.start, "end": a.end},
        "method": "query_range step=86400 with increase(...[1d]); bucket at T is usage day T-1",
        "endpoint": "Grafana datasource proxies uid=prometheus and uid=gmp-cloud-run on monitor.omi.me",
        "daily": {},
    }
    for uid, queries in (("prometheus", DAILY), ("gmp-cloud-run", GMP_DAILY)):
        for name, q in queries.items():
            q_start = t0_pinecone if name in PINECONE_OPEN_MONTH_SERIES else t0
            r = call(
                datasource_url(root, uid),
                tok,
                "query_range",
                [
                    ("query", q),
                    ("start", str(int(q_start.timestamp()))),
                    ("end", str(int(t1.timestamp()))),
                    ("step", "86400"),
                ],
            )
            out["daily"][name] = {"query": q, "datasource": uid, "result": r}
            n = len(r.get("data", {}).get("result", [])) if r.get("status") == "success" else 0
            sys.stderr.write("%s (%s): %s series=%d\n" % (name, uid, r.get("status"), n))
    raw = pathlib.Path(a.raw)
    raw.mkdir(parents=True, exist_ok=True)
    (raw / "prom_stt_7d.json").write_text(json.dumps(out, indent=1))
    sent = {}
    for s in out["daily"]["d_vad_gate_audio_seconds"].get("result", {}).get("data", {}).get("result", []):
        if s["metric"].get("outcome") == "sent":
            for ts, v in s["values"]:
                day = (dt.datetime.fromtimestamp(int(ts), dt.timezone.utc) - dt.timedelta(days=1)).date().isoformat()
                sent[day] = sent.get(day, 0.0) + float(v) / 3600
    for d in sorted(sent):
        sys.stderr.write("  %s vad sent %.0f h\n" % (d, sent[d]))
    if not sent:
        sys.stderr.write("WARNING: no VAD 'sent' series; stt_vendor_* will be zero for this window\n")


if __name__ == "__main__":
    main()
