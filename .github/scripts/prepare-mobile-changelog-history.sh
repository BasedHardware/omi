#!/usr/bin/env bash
# Train deltas need first-parent history before each live store boundary.
# Keep the selected checkout intact; a fetch failure must stop the writer.
set -euo pipefail
if [[ "$(git rev-parse --is-shallow-repository)" == true ]]; then
  git fetch --tags --unshallow origin
fi
