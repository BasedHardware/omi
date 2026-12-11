# Slice 1a oracle

Round 13 base `4eea163ae93f5d84aabd7a75c7ad367708a26f55`. The stock Go replay
used loopback Firestore and Redis, the Python recording at
`e30f1df08688c5a4dfdf9f3319072f8717418e10`, and harness digest `64c899de79eb`.

| Check | Round 13 result |
| --- | --- |
| `make parity UNIT=integrations` | **43/47 (0.91)**, 47 executed, 0 execution errors, 5 unexplained differences, 1 read-cost overrun, no stale or uncovered rules |
| `make parity-selftest UNIT=integrations` | **204/204 (100%)** comparator mutations and **8/8** token mutations detected |
| `make parity-mutate UNIT=integrations SEED=1` | 20 buildable mutants selected. The runner requires every baseline case to pass before replaying mutants. The official kill rate and survivor count are unmeasured. |
| `go build ./...`, `go vet ./...`, `make arch`, `make lint` | Passed, 0 lint issues |
| `lanecheck -unit integrations` | 0 violations against Round 13 |
| Firestore and Redis `go test -race -count=1` | Passed for `internal/integrations`, `internal/adapters/integrationsstore`, `cmd/parityd`, and `cmd/apid` |

Round 13 applied the [case-specific expectations](requests/round-13-expectations.md)
on the integration branch. The 47 recorded cases cover all 13 Slice 1a routes.
The shared staging mount is limited to local demo emulators. Slices 1b, 2b, and 3
remain gated and unmounted.

## Dependencies for the four failing cases

| Case suffix after `integrations-` | Measured difference | Required owner change |
| --- | --- | --- |
| `memories-locked-preview` | 500 instead of 200 with one memory | Memories must expose the canonical and historical list through `MemoryViews`, with merged ordering and pagination, a validated projection, and the lock flag. Then bind it in the shared staging composition. The current Go Memories adapter exposes review detail only. |
| `conversations-filter-and-segment-limit` | One extra conversation | Conversations Read must expose the integration list projection and bind it to the staging view. Validate required summary fields before converting them to strings, preserve valid empty overviews, and supply the redacted summary and transcript. The first-party list converts both an absent overview and an empty overview to the same empty string. |
| `developer-memories-key-invalid` | 403 detail is `Invalid API key` instead of `Invalid integrationAPI key` | The HTTP shell must expose the matched route pattern to the shared developer-key authenticator. Integrations can then select the Memories wording while keeping the same key check and the generic wording on the other routes. |
| `developer-search-body-required` | Same 422 response with 2 Firestore reads against a ceiling of 0 | The HTTP shell must support an opt-in pure decoder after the bounded body read and before admission. The search endpoint can use the existing decoder there. Valid requests still need key verification and deletion admission. |

The owner boundaries are defined in [the read-port request](requests/app-api-reads.md).
