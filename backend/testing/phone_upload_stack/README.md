# Phone upload stack

Runs the phone's real upload code (`LocalWalSyncImpl`, `SyncUploadGate`, `uploadLocalFilesV2`, the job poller and the
persisted waits) against the real FastAPI sync routes over loopback HTTP. Use it to find or prove a state in which a
recording never leaves the phone. `app/test/harness/phone_sync` alone models the server; this stack does not.

```bash
# The permanent test. Needs flutter, redis-server, cc, Java and backend/.venv.
backend/testing/phone_upload_stack/run.sh

# Sweep of answers, clock changes, restarts and conversation changes. Prints ROW lines and fails on a broken
# invariant: a recording still stuck 16 days after the trouble, or audio deleted without a stored receipt.
# "life" and "go" cases only print a stuck recording, because their trouble may never end.
PHONE_EXPLORE='503' backend/testing/phone_upload_stack/run.sh \
  --test test/harness/phone_sync/real_server_explore.dart

# Same, with the real Go session service. Also needs go and Postgres 16.
PHONE_EXPLORE='go ' backend/testing/phone_upload_stack/run.sh --go \
  --test test/harness/phone_sync/real_server_explore.dart
```

`--go` also gives the API production's upload switches (read from `backend/deploy/runtime_env.yaml`), opens Go intake and
puts every owner in its percent, so all cases run the way production does. Leave `PHONE_EXPLORE` out for the full sweep.
`--show-log <pattern>` prints matching lines from each process log.

`PHONE_EXPLORE` keeps cases whose name contains the text. `PHONE_EXPLORE_SEED` replays one random
sequence and `PHONE_EXPLORE_COUNT` sets how many run from that seed (200 from seed 1 by default). Each new kind of
failure prints one `FAIL seed=…` line with the fewest steps that still cause it. `KNOWN` lines are states that
`knownStuck` in `invariants.dart` lists until they are fixed. Add `--timeout` for a long run.
The nightly run of the `journeys-hermetic` job (`.github/workflows/mobile-app-checks.yml`) runs the
permanent cases. A plain `flutter test` skips them.

All three permanent cases passed on 2026-12-24 with #29815 and #29784 merged.

## How it works

- `run.sh` starts a private Firestore emulator (and Postgres with `--go`). `run.py` starts Redis and the API with the
  fakes and the no-egress guard of `sync_cloud_tasks_stack`, then the Flutter test.
- `clock_shim.c` adds one shared offset to wall time in Python, Redis, Dart and Go, so a test can move all of them by
  73 hours at once. Firestore and Postgres keep real time.
- `app.py` adds `/__phone/<op>` to seed accounts and conversations, record each request, and answer in front of the
  API for replies the API itself cannot be made to give. Those are marked `injected` in the log.

## Limits

- A restart is simulated in one Dart process. The harness repeats the app's cold-start steps in `Phone.boot`; keep
  them in step with `main.dart`, `SyncProvider` and `UserProvider`.
- The app's sync coordinator, Wi-Fi rules, background windows and on-device transcription do not run.
- Without `--pipeline`, accepted audio is not transcribed. The Go service admits uploads to a real Postgres
  and an in-memory object store but never transcribes.
