# Task integration API

Own the Slice 1 routes and the separately registered task settings and OAuth units. Parse the Python request and Firestore record shapes, then calculate stable IDs and request hashes. This package does no I/O.

| Contract | Verification |
| --- | --- |
| Identical bytes for receipt hashes across runtimes, including null defaults, Unicode, offsets and floats | `TestRequestHashesAndNormalizedFieldsMatchPython` |
| Three GETs have access only to the read port | `TestOnlySideEffectFreeGETsUseReadCapability` |
| FastAPI issue messages and JSON character offsets | `TestValidationDetails`, `TestBadJSONPositionsCountCharacters` |
| Read-only mounting rejects all five mutations and admits the three GETs together | `TestMountReadOnly` |

## Task settings and authorization

The full-mode units `task-settings` and `task-oauth` require explicit selection.
Authorization returns a URL and writes a ten-minute Redis binding. The Python
callbacks consume it. Supply `BASE_API_URL` and the configured providers'
`ASANA_CLIENT_ID`, `CLICKUP_CLIENT_ID`, `GOOGLE_TASKS_CLIENT_ID` and
`TODOIST_CLIENT_ID`. Settings write the selected default on the user and
connection fields under `task_integrations`. Both units use the activity hook.

The Python comparisons in `cmd/apidreplay` cover sparse edits, new sign-ins,
selection clearing, the default, retries, device activity and deletion.
The recorder freezes random OAuth inputs. Replay checks the live Redis key,
owner, value, expiry and URL together, allowing a fresh nonce. A new sign-in
also gets a fresh UUID4. These handlers have no provider or Postgres calls.

Refresh either archive from backend-go with the backend virtualenv installed.

```sh
unit=task-settings
cases=$(mktemp -d)
archive=cmd/apidreplay/testdata/$unit.tar.gz
tar xzf "$archive" -C "$cases"
(cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit "$unit" --dir "$cases" --jobs 3)
(cd "$cases" && tar --sort=name --mtime=@0 --owner=0 --group=0 -cf - *.json) | gzip -n -9 >"$archive"
./scripts/with-redis.sh ./scripts/with-firestore.sh go test -count=1 -v ./cmd/apidreplay -run 'TestTask(OAuth|Settings)Python'
```
