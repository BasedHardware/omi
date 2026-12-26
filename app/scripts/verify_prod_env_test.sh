#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
fixture_dir="$(mktemp -d)"
trap 'rm -r "$fixture_dir"' EXIT
cd "$fixture_dir"

expect_failure() {
  local expected="$1"
  local output
  if output="$("$script_dir/verify_prod_env.sh" 2>&1)"; then
    echo "FAIL: expected rejection with diagnostic '$expected'." >&2
    exit 1
  fi
  if [[ "$output" != *"$expected"* ]]; then
    echo "FAIL: unexpected diagnostic: $output" >&2
    exit 1
  fi
}

expect_failure 'missing lib/env/prod_env.g.dart'
mkdir -p lib/env
cat >lib/env/prod_env.g.dart <<'DART'
final class _ProdEnv {
  static final String? apiBaseUrl = null;
}
DART
expect_failure 'null apiBaseUrl'

cat >lib/env/prod_env.g.dart <<'DART'
final class _ProdEnv {
  static const List<int> _enviedkeyapiBaseUrl = <int>[1];
  static const List<int> _envieddataapiBaseUrl = <int>[96];
  static final String? apiBaseUrl = String.fromCharCodes(
    List<int>.generate(_envieddataapiBaseUrl.length, (int i) => i, growable: false)
        .map((int i) => _envieddataapiBaseUrl[i] ^ _enviedkeyapiBaseUrl[i]),
  );
  static final String? intercomAppId = null;
}
DART
"$script_dir/verify_prod_env.sh"
echo 'verify_prod_env passed missing, null, and populated fixtures'
