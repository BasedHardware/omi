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

## Provider directories, tasks and callbacks

Select `task-asana`, `task-clickup`, `task-provider`, `task-callback`,
`integration-url` and `integration-callback` explicitly in full mode.
The directory GETs can refresh a grant or mark a refused sign-in. They
return the provider's dictionaries under the named collection field.
Asana projects follow offsets. ClickUp lists preserve the first instance
of each ID across folderless, embedded and separately fetched lists.

Use the four task client IDs above, their corresponding `_CLIENT_SECRET`
values, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `BASE_API_URL`.
Allow HTTPS to app.asana.com, api.clickup.com, todoist.com, api.todoist.com,
oauth2.googleapis.com and tasks.googleapis.com. Keep the four literal
task callbacks ahead of the generic integration callback. Both callback
units need Redis GETDEL on the same OAuth state database used by the
issuers. The Calendar URL uses SETEX. The Firestore service account needs
the existing account gate and activity permissions plus transactional
reads and writes on the owner's task_integrations and integrations
documents. No composite indexes or SQL grants are needed.

Use the archive refresh command above for each unit and change the test
selector to `Test(TaskAsana|TaskClickUp|TaskProvider|TaskCallback|IntegrationURL|IntegrationCallback)Python`.
The Python recorder and Go replay each send real HTTP to a loopback stub.
Replay compares origin, method, escaped path, query, content type, auth
digest and body digest in order. JSON hashing ignores object key order.
The URL outage case supplies the recorder's driver message after checking
that the Redis dial failed. Actual driver messages differ by runtime.

Typical Firestore reads per request are shown as Go / Python.

| Operation | Reads |
| --- | --- |
| Directory or create | 3 / 4 |
| Create with user timezone lookup | 4 / 5 |
| Refresh or refusal | 5 / 6 |
| Calendar URL | 1 / 3 |
| Callback with a new grant | 2 / 2 |
| Callback with consumed state | 0 / 0 |

The task callback HTML uses a success heading even for exchange or storage
errors. Check the deep link for the outcome. Retry fixtures start with
the first callback's recorded document and the consumed state absent.
