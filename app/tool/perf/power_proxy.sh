#!/usr/bin/env bash
# Tier 1 power-proxy scorer/comparator (no device). See tool/perf/POWER_README.md.
#   bash app/tool/perf/power_proxy.sh score BUNDLE.json --out DIR [--event-log LOG.jsonl]
#   bash app/tool/perf/power_proxy.sh compare --before A... --after B...
#   bash app/tool/perf/power_proxy.sh proxy --listen-port 18080 --upstream 127.0.0.1:8080 --log LOG.jsonl
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
if [[ "${1:-}" == "proxy" ]]; then
  shift
  exec python3 -I "$here/power_radio_proxy.py" "$@"
fi
exec python3 -I "$here/power_proxy_run.py" "$@"
