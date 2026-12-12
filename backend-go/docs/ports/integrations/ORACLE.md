# Slice 1a oracle

## Wave 5 verification

Base `45998c2c0619652cf3d627c75602b4cca1924fac`. Source comparison used Python
`origin/main` at `8c06ec6afd44a89ddb303bb5491c4ba5122479a1`. Replay used the
unchanged recording at `e30f1df08688c5a4dfdf9f3319072f8717418e10` and harness
`64c899de79eb`. The [Round 13 expectations](requests/round-13-expectations.md)
are unchanged.

| Check | Result |
| --- | --- |
| `make parity UNIT=integrations` | **43/47** passed. 47 executed, 463 comparisons, 4 failing cases, 5 unexplained differences, 1 read overrun, 0 execution errors, 0 stale sources and 0 uncovered rules |
| `make parity-selftest UNIT=integrations` | 204/204 comparator mutations and 8/8 token mutations detected |
| `make parity-mutate UNIT=integrations SEED=1` | 20 mutants written. Baseline failed so the runner skipped replay. Kill rate and survivors unmeasured |
| `make vet`, `make arch`, `golangci-lint run ./...` | All passed, 0 lint issues |
| `go test -race -count=1` with loopback Firestore and Redis | 87 tests including subtests passed, 0 skipped. API 1, domain 2, adapter 54, apid 19, parityd 11 |

### Lane changes

- Audit 3 route ownership is fixed. `internal/api/integrations` declares all 12 GETs
  and one read-only search POST. Both binaries use the same unit. The adapter supplies
  typed handlers. No OAuth, registration or webhook writer is mounted or exercised.
- The 50 local HTTP fixtures use test owner projections. They assert exact Firestore
  reads and zero writes. The memory fixture now includes null content, which is
  skipped like a malformed Python `MemoryDB` instead of becoming an empty preview.
- `TestMessagingSharedReads` measures five reads and zero writes for three channels.
  The switch and subscription are each fetched once per transaction attempt.
  Compare `routers/messaging.py` and `utils/messaging/access.py`.
- `TestSearchSpeakerType` verifies 422 for a numeric speaker ID as specified by
  `models/conversation.py` SearchRequest. The shell still spends two reads on admission.

### Cross-lane dependencies

All four Round 13 cases still fail on the shared mount. No expected answers or read
ceilings were changed. `cmd/internal/staging/integrations.go` supplies no memory
reader and uses a first-party conversation view. Python `routers/integration.py`
uses `MemoryService.read` and validates the presented rows from
`database/conversations.py` against `models/integrations.py`.
The shell's `apix/admit.go` supplies only path values, query and headers to
authentication. The four developer routes all use the same `{app_id}` parameter.
`apix/pipeline.go` admits the request before the typed decoder runs.

| Case suffix after `integrations-` | Measured difference | Required owner change |
| --- | --- | --- |
| `memories-locked-preview` | 500 instead of 200 with one memory | Memories must expose the canonical and historical list through `MemoryViews`, with merged ordering and pagination, a validated projection, and the lock flag. Then bind it in the shared staging composition. The current Go Memories adapter exposes review detail only. |
| `conversations-filter-and-segment-limit` | One extra conversation | Conversations Read must expose the integration list projection and bind it to the staging view. Validate required summary fields before converting them to strings, preserve valid empty overviews, and supply the redacted summary and transcript. The first-party list converts both an absent overview and an empty overview to the same empty string. |
| `developer-memories-key-invalid` | 403 detail is `Invalid API key` instead of `Invalid integrationAPI key` | The HTTP shell must expose the matched route pattern to the shared developer-key authenticator. Integrations can then select the Memories wording while keeping the same key check and the generic wording on the other routes. |
| `developer-search-body-required` | Same 422 response with 2 Firestore reads against a ceiling of 0 | The HTTP shell must support an opt-in pure decoder after the bounded body read and before admission. The search endpoint can use the existing decoder there. Valid requests still need key verification and deletion admission. |

The owner boundaries are defined in [the read-port request](requests/app-api-reads.md).
