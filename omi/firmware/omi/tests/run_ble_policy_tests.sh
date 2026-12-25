#!/usr/bin/env bash
# Host tests for the CV1 link policy: button gestures, who may pair, the bond
# clear transaction, developer access and the SAFE settings store.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cc_bin="${CC:-cc}"

if ! command -v "$cc_bin" >/dev/null 2>&1; then
    echo "run_ble_policy_tests: no C compiler ($cc_bin) available" >&2
    exit 1
fi

# Run the gesture state machine at the firmware's real poll interval and times.
button_define() {
    sed -n "s/^#define $1 \\([0-9][0-9]*\\).*/\\1/p" "$here/../src/lib/core/button.c"
}
interval="$(button_define BUTTON_CHECK_INTERVAL)"
tap_max="$(button_define TAP_THRESHOLD)"
double_tap_window="$(button_define DOUBLE_TAP_WINDOW)"
long_press="$(button_define LONG_PRESS_TIME)"
if [ -z "$interval" ] || [ -z "$tap_max" ] || [ -z "$double_tap_window" ] || [ -z "$long_press" ]; then
    echo "run_ble_policy_tests: button timing defines not found in button.c" >&2
    exit 1
fi

out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT

"$cc_bin" -std=c11 -Wall -Wextra -Werror -DTICK_MS="$interval" -DTAP_MAX_MS="$tap_max" \
    -DDOUBLE_TAP_WINDOW_MS="$double_tap_window" -DLONG_PRESS_MS="$long_press" -o "$out/test_button_gesture" \
    "$here/test_button_gesture.c" "$here/../src/lib/core/button_fsm.c"
"$out/test_button_gesture"
"$cc_bin" -std=c11 -Wall -Wextra -Werror -o "$out/test_pairing_policy" "$here/test_pairing_policy.c"
"$out/test_pairing_policy"
"$cc_bin" -std=c11 -Wall -Wextra -Werror -I"$here/ble_policy_stubs" -o "$out/test_settings_fallback" \
    "$here/test_settings_fallback.c"
"$out/test_settings_fallback"

# The firmware's own transaction, against a settings store that can lose power.
{
    awk '/^static bool run_bond_clear\(uint8_t pending\)/{f=1} f{print} f&&/^}$/{exit}' "$here/../src/lib/core/ble_pairing.c"
    awk '/^int ble_pairing_start\(void\)/{f=1} f{print} f&&/^}$/{exit}' "$here/../src/lib/core/ble_pairing.c"
} >"$out/clear.inc"
if ! grep -q "^static bool run_bond_clear" "$out/clear.inc" || ! grep -q "^int ble_pairing_start" "$out/clear.inc"; then
    echo "run_ble_policy_tests: bond clear not found in ble_pairing.c" >&2
    exit 1
fi
"$cc_bin" -std=c11 -Wall -Wextra -Werror -I"$out" -o "$out/test_consent_transaction" "$here/test_consent_transaction.c"
"$out/test_consent_transaction"
