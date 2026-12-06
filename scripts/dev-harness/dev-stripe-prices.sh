#!/usr/bin/env bash
set -euo pipefail
# Read production's plan prices from Stripe into the local price cache (dev_harness.local_stripe_prices).
# The key is taken out of the environment before anything starts and reaches the fetch only on stdin,
# so no process this script starts can inherit it.
_omi_price_read_key="${OMI_LOCAL_STRIPE_PRICE_READ_KEY:-}"
unset OMI_LOCAL_STRIPE_PRICE_READ_KEY
# shellcheck source=_source_local_dev_env.sh
source "$(dirname "$0")/_source_local_dev_env.sh"
# shellcheck source=_resolve_python.sh
source "$(dirname "$0")/_resolve_python.sh"
cd "$(dirname "$0")/../.."
PYTHON_BIN="$(dev_harness_python)"
HARNESS_PYTHONPATH="$(dev_harness_pythonpath "$PYTHON_BIN" scripts/dev-harness)"
dev_harness_require_cli "$PYTHON_BIN" "$HARNESS_PYTHONPATH"
printf '%s' "$_omi_price_read_key" | PYTHONPATH="$HARNESS_PYTHONPATH" "$PYTHON_BIN" -m dev_harness.cli stripe-prices --key-stdin
