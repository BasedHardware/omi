# Chat session HTTP rules

| Rule | Test |
| --- | --- |
| Missing or null patch fields leave values alone. Explicit false and empty titles reach the store. | `TestDecodeSessionPatchUsesExplicitFalseAndEmptyTitle` |
| Title length counts Unicode code points. Malformed bodies and invalid page bounds produce 422. | `TestDecodeSessionValidation` |
| Session scope takes priority. A reconcile cursor must be a single document ID. | `TestDecodeHistoryValidation`, adapter `TestHistoryOffsetReconcileAndCount` |
| UTC timestamps use the Python wire precision. | `TestTimestampUsesPythonMicroseconds` |

## Mobile history and reports

The separate `chat-data` unit has no deployment selection. History uses the
explicit session or the most recent session by creation time, then falls back
to the app partition. Device results use the same Redis as Python's waiting
tool. Reports use the message's public ID, even when its document key differs.

The desktop save route shares this unit so that selecting the established
session unit alone never adds a journal writer. A retry checks identity before
the revision. A newer revision invalidates context without incrementing the
session count. The user activity marker uses Redis with a 14-day lifetime.
Device admission follows the reviewed manifest in `backend/route_policy_manifest.yaml`.
Keep generation, provider operations and attachment cleanup on Python. The
session cases cover the default channel cohort. Thumbnail cache misses need
the Python signer.

### Reproduce from backend-go

After recording, compact the JSON whitespace and refresh the manifest hashes
to keep the corpus small. The recorder's byte check uses expanded JSON.

```sh
for unit in chat-sessions chat-data chat-device chat-save; do
  (cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go \
    .venv/bin/python -m parity.port_goldens record --unit "$unit" \
    --dir "../backend-go/cmd/apidreplay/testdata/$unit")
done
python3 - <<'PY'
import json
from pathlib import Path
from parity.port_goldens.snapshot import case_files, write_manifest

for unit in ('chat-sessions','chat-data','chat-device','chat-save'):
    directory = Path('cmd/apidreplay/testdata') / unit
    commits = set()
    for path in case_files(directory):
        case = json.loads(path.read_text())
        commits.add(case['python']['commit'])
        path.write_text(json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n')
    commit, = commits
    write_manifest(directory, unit, commit)
PY
scripts/with-redis.sh scripts/with-firestore.sh go test -race ./cmd/apidreplay -run TestChat
```
