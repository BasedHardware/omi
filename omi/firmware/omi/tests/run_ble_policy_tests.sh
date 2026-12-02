#!/usr/bin/env bash
# Host tests for the CV1 BLE consent policy: button gestures and the pairing window.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cc_bin="${CC:-cc}"

# Run the gesture state machine at the firmware's real poll interval.
interval="$(sed -n 's/^#define BUTTON_CHECK_INTERVAL \([0-9][0-9]*\).*/\1/p' "$here/../src/lib/core/button.c")"
if [ -z "$interval" ]; then
    echo "run_ble_policy_tests: BUTTON_CHECK_INTERVAL not found in button.c" >&2
    exit 1
fi

out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT

"$cc_bin" -std=c11 -Wall -Wextra -Werror -DTICK_MS="$interval" -o "$out/test_button_gesture" "$here/test_button_gesture.c"
"$out/test_button_gesture"
"$cc_bin" -std=c11 -Wall -Wextra -Werror -o "$out/test_pairing_window" "$here/test_pairing_window.c"
"$out/test_pairing_window"
