#!/usr/bin/env bash
# Host tests for the CV1 BLE policy: button gesture, pairing window, the
# error-reporting bond store, the pairing policy block of transport.c and the
# SAFE settings fallback.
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
"$cc_bin" -std=c11 -Wall -Wextra -Werror -o "$out/test_pairing_window" "$here/test_pairing_window.c"
"$out/test_pairing_window"
"$cc_bin" -std=c11 -Wall -Wextra -Werror -I"$here/ble_policy_stubs" -o "$out/test_settings_fallback" \
    "$here/test_settings_fallback.c"
"$out/test_settings_fallback"
"$cc_bin" -std=c11 -Wall -Wextra -Werror -DBOND_STORE_HOST_TEST -I"$here/ble_policy_stubs" -o "$out/test_bond_store" \
    "$here/test_bond_store.c" "$here/../src/bond_store.c"
"$out/test_bond_store"
# The pairing policy block from transport.c, verbatim.
awk '/^\/\/ Pairing policy$/{f=1} /^int transport_off\(\)/{f=0} f' "$here/../src/lib/core/transport.c" >"$out/pairing_policy.inc"
if ! grep -q "static int register_recovery_pairing_policy" "$out/pairing_policy.inc"; then
    echo "run_ble_policy_tests: pairing policy block not found in transport.c" >&2
    exit 1
fi
# The production boot loads, verbatim: the normal "omi" load and the
# Bluetooth subtree load that normal mode and automatic SAFE run.
{
    awk '/^int app_settings_init\(void\)$/{f=1} f{print} f&&/^}$/{f=0}' "$here/../src/settings.c"
    awk '/^static int ensure_local_ble_identity\(void\)$/{f=1} f{print} f&&/^}$/{f=0}' \
        "$here/../src/lib/core/transport.c"
} >"$out/boot_loads.inc"
if ! grep -q "^int app_settings_init" "$out/boot_loads.inc" ||
    ! grep -q "^static int ensure_local_ble_identity" "$out/boot_loads.inc"; then
    echo "run_ble_policy_tests: boot loads not found in settings.c or transport.c" >&2
    exit 1
fi
"$cc_bin" -std=gnu11 -Wall -Wextra -Werror -DBOND_STORE_HOST_TEST -I"$out" -I"$here/ble_policy_stubs" -o "$out/test_bond_policy" \
    "$here/test_bond_policy.c" "$here/../src/bond_store.c"
"$out/test_bond_policy"
