# Screen frames oracle

Round 12 integration base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`.
The pinned Python sources recorded at `35772bc7cfaf158a4954b4fa3ecc121d9e91b965`
with harness digest `58981b0b233a`. The 46 synthetic cases cover all 17
registered routes. The recorder ran FastAPI and the Go harness ran parityd
against loopback Firestore. The Go harness also started a private Redis.

| Check | Result |
| --- | --- |
| Reverse rerecord | 47/47 identical files, including the manifest. |
| Standard replay | 44/46 (0.96), 0 errors, 0 unexplained differences, 2 cost overruns, 670 comparisons |
| Comparator self-test | 209/209 (100%), 0 missed. Token self-test 8/8. |
| Official dual-oracle gate, seed 1 | Generated 20 mutants. Replay stopped before scoring them because the standard baseline failed two cost checks. |
| Diagnostic replay | 46/46 (1.00), 0 errors, 0 unexplained differences, 0 cost overruns, 670 comparisons. |
| Diagnostic dual-oracle gate, seed 1 | 19/20 (95%), 0 must-kill survivors, 0 unbuilt. Replay killed 15 and package tests killed 4. |
| Build and vet | `go build ./...` and `go vet ./...` passed. |
| Architecture and lint | `make arch` passed. `make lint` reported 0 issues. |
| Firestore and Redis race check | Passed for `internal/api/screenframes`, `internal/adapters/screenframestore`, `cmd/apid` and `cmd/parityd`. |
| Ownership | `lanecheck` passed against the pinned Round 12 base. |

The two standard failures come from persisting and acknowledging a durable
cleanup receipt for one screenshot. Python billed four writes and one
delete in each case. Go billed five writes and two deletes. The
[Round 13 request](requests/round-13-expectations.md) gives the exact
case-specific budget changes for the Captain. The diagnostic used the
Round 12 runner with only those two budgets applied in a scratch copy.
Replay killed both required mutants on `screen-frames-delete-all`.
The survivor inverts the photo metadata error check at
[`pixels.go:200`](../../../internal/api/screenframes/pixels.go#L200).
The live replay photo case exercises missing evidence, while the
successful binary read runs in the Go adapter suite.

The corpus exercises authentication, deletion and generation fences,
device and conversation binding, queue deduplication and expiry, UTC
activity filters, and screenshot sharing and deletion. Upload and photo
replay cover refusals. The Go Firestore tests cover the successful binary
upload, concurrent promotion and JPEG read, plus the upload receipt and
promotion write counts.

From `backend-go`, with local-only fixtures and no credentials:

```sh
export BUCKET_SCREEN_FRAMES=based-hardware-dev-screen-frames
make parity-record UNIT=screen-frames
make parity-rerecord UNIT=screen-frames
make parity UNIT=screen-frames
make parity-selftest UNIT=screen-frames
make parity-mutate UNIT=screen-frames SEED=1
```
