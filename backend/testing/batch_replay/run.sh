#!/usr/bin/env bash
set -euo pipefail

backend="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$backend"
# Start with no inherited credentials, endpoints, or proxy settings. The
# Python guard blocks non-loopback sockets and replaces ambient Google ADC.
# The OS sandbox covers native clients, including any gRPC C extensions.
exec /usr/bin/env -i PATH=/opt/homebrew/bin:/usr/bin:/bin PYTHONNOUSERSITE=1 BATCH_REPLAY_EMULATOR="${BATCH_REPLAY_EMULATOR:-}" \
  /usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)(allow network-bind (local ip "localhost:*"))(allow network-inbound (local ip "localhost:*"))(allow network-outbound (remote ip "localhost:*"))' \
  .venv/bin/python -m testing.batch_replay.driver.main "$@"
