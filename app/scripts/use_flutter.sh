#!/usr/bin/env bash
# Keep Flutter and its sibling Dart together. Bootstrap also checks FLUTTER_PIN.
use_app_flutter() {
  local app_dir="$1" sdk_bin
  FLUTTER_PIN="$(sed -n 's/.*"flutter"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$app_dir/.fvmrc" | head -1)"
  for sdk_bin in "$app_dir/.fvm/flutter_sdk/bin" "$HOME/fvm/versions/$FLUTTER_PIN/bin"; do
    if [[ -x "$sdk_bin/flutter" ]]; then
      export PATH="$sdk_bin:$PATH"
      return
    fi
  done
  # Otherwise leave the caller's PATH unchanged.
}

# Run directly to print the resolved PATH. app/test.sh uses this form because
# contracts/spine forbids sourcing helpers that could shadow the suite command.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  use_app_flutter "$1"
  printf '%s\n' "$PATH"
fi
