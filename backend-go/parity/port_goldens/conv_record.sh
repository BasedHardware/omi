#!/usr/bin/env bash
# Record the conversations-read goldens end to end (SCA-9191). From backend/:
#   ../backend-go/scripts/with-firestore.sh ../backend-go/parity/port_goldens/conv_record.sh [--check]
# 1. write the cases (seeds through Python's write encoder); 2. record them; 3. write the cases
# that need a recorded answer (cursor pages) and record those; 4. copy each component's taps to
# its testdata. --check records into a temp dir instead and requires identical bytes.
set -euo pipefail
py=(env PYTHONPATH=../backend-go .venv/bin/python)
if [[ "${1:-}" == "--check" ]]; then
  "${py[@]}" -m parity.port_goldens record --unit conversations-read --check
  exec python3 ../backend-go/parity/port_goldens/conv_split.py --check
fi
"${py[@]}" -m parity.port_goldens.conv_cases
"${py[@]}" -m parity.port_goldens record --unit conversations-read || true
"${py[@]}" -m parity.port_goldens.conv_cases
status=0
for path in ../backend-go/parity/corpus/conversations-read/conversations-read-*.json; do
  if ! grep -q '"then"' "$path"; then
    id=$(basename "$path" .json)
    "${py[@]}" -m parity.port_goldens record --unit conversations-read --case "$id" || status=2
  fi
done
python3 ../backend-go/parity/port_goldens/conv_split.py
exit $status
