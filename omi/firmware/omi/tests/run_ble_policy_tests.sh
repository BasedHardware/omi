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

"$cc_bin" -std=c11 -Wall -Wextra -Werror -I"$here/ble_policy_stubs" -o "$out/fallback" "$here/test_settings_fallback.c"
"$out/fallback"

# Compile the firmware's transaction with an interruptible settings backend.
awk '/^static bool run_bond_clear\(uint8_t pending\)/{emit=1} emit{print} emit&&/^}/{exit}' "$here/../src/lib/core/ble_pairing.c" > "$out/clear.inc"
awk '/^int ble_pairing_start\(void\)/{emit=1} emit{print} emit&&/^}/{exit}' "$here/../src/lib/core/ble_pairing.c" >> "$out/clear.inc"
"$cc_bin" -std=c11 -Wall -Wextra -Werror -I"$out" -o "$out/transaction" "$here/test_consent_transaction.c"
"$out/transaction"
