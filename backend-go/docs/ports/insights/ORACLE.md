# Insights oracle

Round 12 base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`. The goldens exercise
the real FastAPI routes with synthetic documents and credentials, a fixed clock,
and a private loopback Firestore emulator. Replay compares HTTP responses, stored
changes, outbound effects, and operation counts.

| Rule | Observable contract |
| --- | --- |
| `insights.advice_create` | Trim content, apply defaults, and write under the authenticated owner. Validate content and reject creation during account deletion. |
| `insights.advice_list` | Filter before paging and drop malformed records after paging. Reject invalid limits and unauthenticated requests. |
| `insights.advice_patch` | Preserve absent fields, accept both flags, and return 404 for a missing or malformed result. |
| `insights.advice_delete` | Delete the owner's item and return 404 for a missing or foreign item. |
| `insights.advice_mark_read` | Mark explicitly unread items in bounded commits, including dismissed items. |
| `insights.wrapped_read` | Return saved data and progress, redact internal errors, and reject unsupported years and deletion-fenced reads. |
| `insights.graph_read` | Prefer canonical data. In legacy fallback, preserve stored graph fields and suppress superseded citations. |
| `insights.graph_canonical` | Distinguish missing and corrupt state, filter eligible catalog items, and sign revision-bound cursors. |
| `insights.graph_delete` | Verify canonical authority inside each bounded delete transaction. Refuse corrupt heads and any existing assertion. |

The corpus uses the shared `D1` accounting rule for transactional deletion-marker
reads. Admission and ordinary reads remain in the cost comparison. Read and write
operations retain the owner fence. Graph deletion checks canonical authority once
per transaction, with at most 500 combined node and edge deletes per commit.

Use the synthetic cursor key for both Python recorder commands so canonical pages
and their signed continuations can be checked byte for byte. From `backend-go`,
run these through `omi-heavy` with the local Firestore and Redis tools available.

```sh
export MEMORY_V3_CURSOR_SECRET=parity-insights-synthetic-cursor-key
export MEMORY_V3_CURSOR_TTL_SECONDS=600
make parity-record UNIT=insights
make parity-rerecord UNIT=insights
make parity UNIT=insights
make parity-selftest UNIT=insights
make parity-mutate UNIT=insights
```

## Round 12 measurements

Python source `8d0a2f9dfca241a52f229abce80ab4c127ff588a`.
Harness `58981b0b233a`. Measured 2026-12-11 on m1-mac-studio.
The 39 cases include all 13 staged requests.
The comparator also ran its shared synthetic cases.

| Check | Result |
| --- | --- |
| Standard parity | 39/39, 1.00, 496 comparisons, 0 errors, 0 unexplained differences, 0 cost overruns, 0 uncovered rules, 0 stale sources |
| Reverse recording | 40/40 files byte-identical, 0 differing. |
| Comparator self-test | 178/178 detected, 0 missed |
| Token comparator self-test | 8/8 detected, 0 missed |
| Official Go mutation gate, seed 1 | 18/20 killed (90%), 13 by replay and 5 by package tests. All 3 must-kill mutants killed, 0 unbuilt. |
| Malformed JSON held-out case | 0/1 against Python, 1/1 with the proposed one-read Go expectation. Standard parity remained 39/39 in both runs. |
| Lane ownership | `lanecheck` reported 0 violations against the pinned Round 12 base. |
| Build, vet, architecture, lint | Passed. Lint reported 0 issues. |
| Firestore and Redis race tests | Passed for `internal/api/insights`, `internal/adapters/insightstore`, `internal/platform/redisx`, `cmd/parityd`, and `cmd/apid`. |

The [Round 13 request](requests/round-13-expectations.md) records the shared
admission difference for the held-out case.

The source-mutant plan came from `go run ./tools/mutate -unit insights -seed 1 -out
.parity/insights/mutants`. The official replay used `scripts/parity.sh run -unit
insights -mutants .parity/insights/mutants/plan.json`. The survivors were the
equivalent equality change in legacy label tie-breaking and the malformed JSON
decoder branch covered by the Go package test and held-out request.
