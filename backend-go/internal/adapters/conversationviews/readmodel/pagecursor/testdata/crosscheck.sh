#!/usr/bin/env bash
# Regenerates python_minted.json and go_minted.json against origin/main's Python, then runs the
# Go tests. Needs the monorepo checkout's backend/.venv (make setup) and a fetched origin/main.
# Synthetic secret and data only; no network, Firestore or production secret is touched.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(git -C "$here" rev-parse --show-toplevel)
for f in backend/utils/conversation_page_cursor.py backend/database/conversations.py; do
  if [ "$(git -C "$root" rev-parse "origin/main:$f")" != "$(git -C "$root" hash-object "$root/$f")" ]; then
    echo "crosscheck: $f differs from origin/main; check out origin/main's backend first" >&2
    exit 1
  fi
done
py="$root/backend/.venv/bin/python"
pkg=./internal/adapters/conversationviews/readmodel/pagecursor
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
"$py" -I "$here/oracle.py" mint --backend "$root/backend" > "$here/python_minted.json"
(cd "$root/backend-go" && PAGECURSOR_EMIT="$tmp" go test "$pkg" -run '^TestEmitGoMinted$' -count=1)
"$py" -I "$here/oracle.py" decode --backend "$root/backend" < "$tmp" > "$here/go_minted.json"
(cd "$root/backend-go" && go test "$pkg" -count=1 -v | grep -E '^(--- FAIL|FAIL|ok|PASS)' || true)
echo "crosscheck: origin/main $(git -C "$root" rev-parse --short=12 origin/main)"
