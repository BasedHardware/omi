#!/usr/bin/env bash
set -euo pipefail

generated_env='lib/env/prod_env.g.dart'

if [[ ! -f "$generated_env" ]]; then
  echo "ERROR: missing $generated_env. Run dart run build_runner build from app/." >&2
  exit 1
fi

if grep -Eq '(^|[[:space:]])apiBaseUrl[[:space:]]*=[[:space:]]*null[[:space:]]*;' "$generated_env"; then
  echo "ERROR: $generated_env has a null apiBaseUrl. Set API_BASE_URL in app/.env, run dart run build_runner clean, then regenerate." >&2
  exit 1
elif [[ $? -ne 1 ]]; then
  echo "ERROR: could not check apiBaseUrl in $generated_env." >&2
  exit 1
fi
