#!/usr/bin/env bash
# Breakpad waits without reading stderr. Keep stdout exclusively for symbols.
set -euo pipefail

tmp=${RUNNER_TEMP:-/tmp}
REAL_BIN=${CRASHLYTICS_DUMP_SYMS_REAL_BIN:-}
if [[ -z "$REAL_BIN" ]]; then
  REAL_BIN="$tmp/crashlytics-real-dump_syms.bin"
  if [[ ! -x "$REAL_BIN" ]]; then
    python3 - "$REAL_BIN" "${GRADLE_USER_HOME:-$HOME/.gradle}" "$(dirname "$0")/../android/settings.gradle" <<'PY'
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

target, home, settings = map(Path, sys.argv[1:])
cache = home / "caches/modules-2/files-2.1/com.google.firebase/firebase-crashlytics-buildtools"
pin = re.search(r"""id\s+["']com\.google\.firebase\.crashlytics["']\s+version\s+["']([^"']+)""", settings.read_text())


def priority(jar):
    version = jar.parent.parent.name
    return (bool(pin and version == pin[1]), tuple(map(int, re.findall(r"\d+", version))))


for jar in sorted(cache.glob("*/*/firebase-crashlytics-buildtools-*.jar"), key=priority, reverse=True):
    try:
        with zipfile.ZipFile(jar) as archive:
            binary = archive.read("dump_syms/linux/dump_syms.bin")
    except (KeyError, zipfile.BadZipFile):
        continue
    # Publish only after close, so parallel invocations can immediately exec it.
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        candidate = Path(staging) / target.name
        candidate.write_bytes(binary)
        candidate.chmod(0o700)
        os.replace(candidate, target)
    break
else:
    sys.exit("[dump_syms] Linux binary missing from Crashlytics buildtools cache")
PY
  fi
fi

# libapp.so is Dart AOT (Dart reports symbolicate Dart stacks); full extraction hangs on it,
# so emit only its Breakpad module header (-i).
extra_args=()
mode=full
if [[ $# -gt 0 && "${1##*/}" == "libapp.so" ]]; then
  extra_args=(-i)
  mode=header-only
fi

ERR_FILE=$(mktemp "$tmp/dump_syms.stderr.XXXXXX")
trap 'rm -f "$ERR_FILE"' EXIT
start=$SECONDS
set +e
timeout "${CRASHLYTICS_DUMP_SYMS_TIMEOUT_SEC:-300}" "$REAL_BIN" ${extra_args[@]+"${extra_args[@]}"} "$@" 2>"$ERR_FILE"
rc=$?
set -e
bytes=$(wc -c < "$ERR_FILE")
printf '[dump_syms] lib=%s rc=%d elapsed=%ds stderr_bytes=%d mode=%s\n' \
  "${1##*/}" "$rc" "$((SECONDS - start))" "$bytes" "$mode" >> "${CRASHLYTICS_DUMP_SYMS_LOG:-$tmp/dump_syms.log}" || :
if (( rc != 0 )); then
  tail -c 2048 "$ERR_FILE" >&2 || :
fi
exit "$rc"
