# Authsession parity on Round 11

Measured on m1-mac-studio on 2026-12-11. Integration base
`f310f4d4638fcf73928501fa81200e942e4993c4`. Parity harness
`150508ba082e`. The recorder identifies the Python source commit as
`2939b9cb09775106d09ccfb3cd8ddb427719789c`.

All 64 fixture IDs and inputs were preserved. Redis uses string seeds,
explicit key observation, and a dedicated outage flag. The 24 forms
use URL-encoded `when.text`. The four 422 fixtures compare validation
field names and types using the existing validation normalization.
Three successful token cases assert the additive Go cache headers.

## Recorder and replay

| Check | Evidence |
| --- | --- |
| Original `make parity UNIT=authsession` | Setup rejected the object at `given.redis` in `authsession-callback-apple-denied.json`. After migration the corpus loader accepted all files. |
| `make parity-record UNIT=authsession` | The real Python app on the Firestore emulator produced 46 recordings and rejected 18. The socket guard blocked the provider DNS attempts. Thirteen authorize recordings showed the 404 after TestClient followed the consent redirect. Their fixtures remain unrecorded. The manifest lists 33 usable goldens and all 31 pending cases remain in the corpus. |
| Comparator selftest | 120/120 detected, 0 missed, over 33 live goldens and 3 synthetic comparator cases. |
| `make parity UNIT=authsession` | Exit 2, `SETUP 31 case(s) have no then yet`. The runner executed zero Go cases. The Round 11 daemon registry also lacks an authsession factory. |
| `make parity-mutate UNIT=authsession` | Seed 1 generated 20 compiling candidates. Replay exited 2 at the same setup check, before the baseline or any candidate executed. The kill rate and must-kill survivor count are unmeasured. |

Use the actual 307, its Location, and the OAuth stub effects after the
[recorder update](requests/harness-signed-effects.md). The
[parityd registration](requests/parityd-registration.md) and
[Captain expectations](requests/parity-departures.md) cover the frozen
registry and intentional Go differences. Round 11's empty rule list
does not establish coverage. The [Redis observation request](requests/harness-redis-after.md)
covers writes and TTLs, which are still measured by the Redis tests.

## Go behavior

The HTTP-shell regression reproduced the authorize mount refusal
`Policy.Headers may not list the credential header cookie`. The route
now accepts the public `Accept` header and serves the legacy page
through `Output.Raw` with its declared `legacy_client_page` reason.
The generated Go page matches the 844-byte recorded Python body.

The Redis suite tests single use with
`TestOneCodeRedeemsOnceUnderConcurrency` and
`TestOneStateIsTakenOnceUnderConcurrency`. It also exercises both
stored record shapes, the TTL boundary, and the complete handshake.
OAuth adapter tests use synthetic loopback provider responses. The
rules package checks Python-generated redirect, PKCE, consent, and
HTML vectors.

The manual 14-mutant experiment described by the pre-Round 11 oracle
at `c355992b69b` is historical. It used Go tests before the shared
parity mutation gate was available.

## Verification of the lane changes

`go build ./...`, `go vet ./...` and `make arch` passed. The
module-wide `make lint` retry exited 0 with 0 issues using a private
temporary directory and a 25-minute lint deadline. The first run
reached the default 10-minute deadline.

The Firestore and Redis emulator run of `go test -race -count=1`
passed `internal/api/authsession/...`,
`internal/adapters/authsessionstore`, `internal/adapters/oauthproviders`,
`cmd/apid`, and `cmd/parityd` at `3803cea8afdc`.

`parity lanecheck -base f310f4d4638f -head 3803cea8afdc -unit authsession`
reported 82 files and 0 violations.
