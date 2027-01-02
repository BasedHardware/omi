#!/usr/bin/env bash
# Record the conversations-read goldens end to end (SCA-9191). From backend/:
#   ../backend-go/scripts/with-firestore.sh ../backend-go/parity/port_goldens/conv_record.sh [--check]
# 1. write the cases (seeds through Python's write encoder) and record them all; 2. write the cases
# that need a recorded answer (cursor pages), dropping any recording whose request changed, and
# record every case without one, until none is left; 3. copy each component's taps to its
# testdata. Any failed recording fails the script. --check records into a temp dir instead and
# requires identical bytes.
set -euo pipefail
py=(env PYTHONPATH=../backend-go .venv/bin/python)
corpus=../backend-go/parity/corpus/conversations-read
if [[ "${1:-}" == "--check" ]]; then
  "${py[@]}" -m parity.port_goldens record --unit conversations-read --check
  exec python3 ../backend-go/parity/port_goldens/conv_split.py --check
fi
"${py[@]}" -m parity.port_goldens.conv_cases
"${py[@]}" -m parity.port_goldens record --unit conversations-read
unrecorded() { grep -L '"then"' "$corpus"/conversations-read-*.json || true; }
for _ in 1 2 3; do
  "${py[@]}" -m parity.port_goldens.conv_cases
  pending=$(unrecorded)
  [[ -z "$pending" ]] && break
  for path in $pending; do
    "${py[@]}" -m parity.port_goldens record --unit conversations-read --case "$(basename "$path" .json)"
  done
done
if [[ -n "$(unrecorded)" ]]; then
  echo "conv_record: still unrecorded: $(unrecorded)" >&2
  exit 2
fi
python3 ../backend-go/parity/port_goldens/conv_split.py
