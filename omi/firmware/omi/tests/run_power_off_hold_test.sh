#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
build_dir="$(mktemp -d)"
trap 'rm -rf "$build_dir"' EXIT
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror \
  -I "$here/settings_stubs" \
  "$here/test_power_off_hold.c" -o "$build_dir/power-off-hold-test"
"$build_dir/power-off-hold-test"
