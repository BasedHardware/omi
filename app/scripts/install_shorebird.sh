#!/usr/bin/env bash
set -euo pipefail

: "${SHOREBIRD_TOKEN:?Set the Codemagic omi_mobile_ota group before building}"
# Pin the CLI as well as the Flutter version used by the store workflows.
ref=8e08e77b7ef3e2ce03c27f8da42d8c7972a91a21 # v1.6.156
dir="$HOME/.shorebird"
if [[ ! -d "$dir/.git" ]]; then
  git clone --depth 1 --branch v1.6.156 https://github.com/shorebirdtech/shorebird.git "$dir"
fi
[[ "$(git -C "$dir" rev-parse HEAD)" == "$ref" ]] || { echo "Unexpected Shorebird CLI revision" >&2; exit 1; }
"$dir/bin/shorebird" --version
