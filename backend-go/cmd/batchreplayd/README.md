# Offline batch replay candidate

`batchreplayd` accepts the final-state mode of the [replay protocol](../../../backend/testing/batch_replay/PROTOCOL.md)
on IPv4 loopback. Each case uses a private local Postgres database and an isolated
Firestore emulator project. The candidate stages digest-pinned synthetic PCM,
runs production session intake, claims, settlement and publication, then reads
the quiet transcript from Firestore. SIGTERM shuts down the listener and drops
the case database.

Run from `backend-go` with JDK 21:

```sh
./cmd/batchreplayd/local.sh --go-aa
./cmd/batchreplayd/local.sh --tier S
./cmd/batchreplayd/local.sh --tier C
```

`--go-aa` compares two independent quiet Go states for each S case. The tier
commands compare the quiet Go and Python states. Set `REPLAY_REPORT` to a fresh
directory outside Git worktrees to retain value-free findings. The meter excludes
fixture setup, final observations, migrations and tagged SQL clock adjustments.

`TestSessionReplayPublishesQuietTranscript` exercises private Postgres and the
Firestore emulator. `TestProtocolRejectsOutOfSequenceRequests` and
`TestDatabaseRejectsNonLocalAndAlternateEndpoints` check the transport boundary.
