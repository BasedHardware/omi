# Slice 1a oracle

Round 12 base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`. The recorded Python source
commit is `e30f1df08688c5a4dfdf9f3319072f8717418e10`. The Go replay harness digest is
`58981b0b233a`.

| Check | Result |
| --- | --- |
| `make parity-record UNIT=integrations` | 47 live Python cases across all 13 routes, 0 recording failures |
| `make parity-rerecord UNIT=integrations` | 48/48 files identical in reverse order, including the manifest |
| `make parity UNIT=integrations` | **33/47 (0.70)**, 0 execution errors, 12 unexplained differences, 9 read-cost overruns |
| Isolated replay with the Round 13 proposed expectations | **43/47 (0.91)**, 0 execution errors, 5 unexplained differences, 1 read-cost overrun |
| `make parity-selftest UNIT=integrations` | **204/204 (100%)** comparator mutations detected, plus 8/8 token mutations |
| `make parity-mutate UNIT=integrations SEED=1` | 20 buildable Go mutants. The official gate declined to replay them after the 33/47 unmutated baseline. Kill rate and must-kill survivors are unmeasured. |
| Reduced-corpus diagnostic mutation with seed 1 | **19/20 (95%)**, 0 must-kill survivors, 0 unbuilt mutants, on the 43 passing diagnostic cases |
| `go build ./...`, `go vet ./...`, `make arch`, `make lint` | Passed, 0 lint issues |
| `lanecheck -unit integrations` against Round 12 | 0 violations |
| Firestore and Redis `go test -race -count=1` | Passed in `internal/integrations`, `internal/adapters/integrationsstore`, `cmd/parityd`, and `cmd/apid` |

The Python app ran against a loopback Firestore emulator with synthetic data. The Go
replay used loopback Firestore and Redis. The Go adapter now returns the recorded
plain-text internal error and saves one Firestore read in developer authorization.
It reads global app metadata after the shell's deletion check. Owner projection
reads retain their own transaction fences.

The staged adapter tests exercise forced deletion-authority errors, mid-request
deletion, messaging seat policy, developer grants, numeric boundaries, and
injected peer projections. The live Python recorder keeps messaging rollout
off and returns a provider-unavailable error for nonempty Typesense search.
A route inventory test pins all 13 method and path pairs. Round 12 restricts
the apid mount to local demo emulators.

The [Round 13 expectations request](requests/round-13-expectations.md) lists each
proposed Captain entry and the four remaining shared-shell or owner-port cases.
The isolated replay used a temporary copy of the corpus. Every `expect_go`
value in the lane corpus is null.

Replay killed nine mutants in the reduced-corpus run. Package tests killed ten.
The survivor duplicates the deletion-refusal call in `store.go`. Its first call
always returns an error, so the injected second call is unreachable.
