# telemetry: oracle

Lane `gp-14-telemetry`, 2026-12-10. Unit `telemetry`, 22 routes.

## State

The Python recorder and Go parity daemon are available at integration base
`ca5edc7eeac4d2d2ad29eff23ad0cc6d903e95be`. The telemetry factory mounts the 22
routes through the shared HTTP shell. The Captain owns the
[daemon registration](requests/parityd-registration.md).

Record on the local Firestore emulator with the synthetic unsubscribe key:

```bash
LIFECYCLE_EMAIL_SIGNING_SECRET=test-signing-key make parity-record UNIT=telemetry
```

With the registration temporarily present, the public corpus produced:

```text
PARITY unit=telemetry score=0.70 passed=88 total=125 failed=37 errors=0 unexplained=87 cost_over=3 rules_uncovered=0 stale=0 executed=125 comparisons=3712 python=7fda5858eb81 harness=6b9ddd129506
SELFTEST unit=telemetry mutations=8 cases=127 applied=502 detected=502 missed=0
```

## Python vectors

Four generators under `internal/api/telemetry/rules/gen/` run the serving Python offline
(no store, no network, synthetic keys) and write vectors that Go tests replay:

| Vectors | From Python | Replayed by | Count |
| --- | --- | --- | --- |
| `rules/tables_gen.go` | `config/client_telemetry.py` constants | `TestGeneratedTablesMatchPythonSource` (source digest) | every table |
| `rules/testdata/batch_validation.json` | `validate_batch` | `TestValidateBatchMatchesThePythonContract` | all cases in the file |
| `rules/testdata/batch_plans.json` | `plan_batch` and the documents it writes | `TestPlanBatchMatchesThePythonContract`; on the emulator `TestAcceptStoresWhatPythonStoresForEverySequence` | 7 sequences, 25 steps |
| `rules/testdata/aggregates.json` | the aggregates projection | `TestProjectQueryMatchesThePythonContract` | all cases in the file |
| `rules/testdata/fleet.json` | `validate_summary`, `max_series` | `TestValidateFleetSummaryMatchesThePythonContract`, `TestFleetReasonsAreThePythonReasons` | all cases in the file |
| `rules/testdata/misc.json` | canonical JSON, versions, CSAT config, notice payload, app build | `TestCanonicalJSONMatchesPythonDumps`, `TestCompareVersionsMatchesPython`, `TestNormalizeCSATConfigMatchesPython`, `TestParseNoticeMatchesPython`, `TestAppBuildDoesNotDependOnProcessHistory` | all cases in the file |
| `testdata/http.json` | the six FastAPI routers answering before any store | `TestHandlersAnswerAsTheFastAPIRoutersDo` | 92 recorded, 79 replayed, 13 skipped as the shell's (`requests/apix-shapes.md`) |
| `testdata/models.json` | the pydantic request models and the stored announcement model | six tests in `models_test.go` | 143 bodies, 13 stored documents |

These pin the rules, the request decoding, the wire bodies and the stored telemetry
documents. They do not pin a full request against a seeded store on the Python side: that
is what the corpus is for.

## The cases

126 public files, one per case, id `telemetry-<slug>`. Generated once from a script kept out of
the tree; the files are the source from here on. Seeds that are client-telemetry documents
are the documents Python's `plan_batch` wrote (taken from `batch_plans.json`), not typed.

| Rule id | Route | Cases |
| --- | --- | --- |
| `batches` | 1 | 16 |
| `home-rows` | 2 | 4 |
| `aggregates` | 3 | 9 |
| `seal-day` | 4 | 6 |
| `purge-expired` | 5 | 3 |
| `enroll-channel` | 6 | 4 |
| `fleet` | 7 | 7 |
| `feedback` | 8 | 13 |
| `csat-config`, `csat-rating` | 9, 10 | 3, 8 |
| `unsubscribe-page`, `unsubscribe-write` | 11, 12 | 3, 7 |
| `announcements-public` | 13, 14, 15 | 11 |
| `announcements-pending`, `announcements-dismiss` | 16, 17 | 6, 6 |
| `announcements-admin` | 18 to 22 | 20 |

Cross-cutting ids on the same cases: `auth` (19: every route's missing or wrong
credential), `signed-token` (9), and the departures `D1` (deletion probes and fenced write cases), `T3`, `T10`,
`T11` (2), `T12`, `T14` (with T3). Every route has a success case; every write has a case
whose recorded `firestore_after` will show it.

**Signed token.** Valid, tampered signature, a valid signature attached to another uid, no
dot, missing, and already opted out. There is no expired class: the token carries no time
(`utils/email/lifecycle.py:23-26`). `telemetry-unsubscribe-write-token-has-no-expiry` sends
the same token with the clock ten years on to record that. Tokens are minted with the key
`test-signing-key` for `uid-test-owner` by `mint_unsubscribe_token`
(`TestUnsubscribeTokenIsThePythonToken` checks Go mints the same bytes).

**Harness fixtures**

- the test principal `Authorization: Bearer apitest-admin-key-0123456789abcdefuid-test-owner`;
  operator headers use the same synthetic key without the uid suffix;
- `LIFECYCLE_EMAIL_SIGNING_SECRET=test-signing-key` on both sides;
- `when.query` is a list of `[name, value]` pairs, like `headers`;
- `given.redis` is a map of key to string value (one case: `telemetry-fleet-rate-limited`);
- the deletion marker is `account_deletions/{uid}` with `wipe_status: pending_deletion`.

**Raw requests.** `telemetry-batch-malformed-text` sends malformed JSON through
`when.text` and compares the recorded refusal and store effects. The T9 non-finite
literals retain focused coverage in `TestBatchBodyWithANonJSONLiteralIsNotJSON`.

## Cost table

Firestore reads (R) and writes (W) per request as designed, from the adapter's code. They
are **not measured**: the measured numbers are the `cost` block the recorder and `parityd`
write. `n` events, `u` upload attempts, `d` days, `s` shards, `h` signal hours.

| Route | Python (read from the code) | Go (as built) |
| --- | --- | --- |
| 1 batch | R `1+n+u+d+s+(h..2h)`, W `1+2n+u+d+s+(h..2h)` | the same + R 1 (marker) |
| 1 batch, rate limited | R as above, W 0 | R 2, W 0 |
| 1 batch, stored conflict | R as above, W 1 (rate) | the same + R 1 |
| 3 aggregates over `D` days | R `D` + shards + up to 256 rate documents + 1 + hinted owners | R `D` + shards; with voice rows + 1 + distinct actors |
| 8 feedback | R 1 to 3, W 1 | R 1 (marker) + 1 to 3, W 0 or 1 |
| 9 CSAT config | R 0 or 1 | R 0 or 1 |
| 10 CSAT rating | R 0 or 1, W 1 | R 2 (marker, rating) + 1 with a cold cache, W 0 or 1 |
| 12 unsubscribe write | W 1 | R 1 (marker), W 0 or 1 |
| 13 to 15, 18 lists | R one per matching document | the same, in pages of 500 |
| 16 pending | R dismissals + active announcements | R 1 (marker) + the same |
| 17 dismiss | R 1, W 1 | R 1 (marker) + 1, W 1 |
| 19 get | R 1 | R 1 |
| 7 fleet | 1 Redis script | 1 Redis script |
| 2, 11 | 0 | 0 |
| 4, 5, 6, 20, 21, 22 | see DESIGN | seal, purge, enrollment and announcement writes use the global transaction |

H1 subtracts transaction fence reads in D1 cases. Shell gate reads and ordinary
store reads stay in the comparison. The unsubscribe update uses the store's
existence precondition in the fenced transaction, so it needs no user document
lookup and cannot recreate an absent account.

## Round 9 replay

At integration `08132ca50cdc`, the lane replay passed 96 of 126 cases (0.76).
All 126 executed, with zero setup errors, stale sources, uncovered rules, or
read-cost overruns. The comparator selftest detected 512 of 512 injected
changes. The Go mutation gate requires a 1.00 baseline.

| Remaining cases | Count | Difference |
| --- | ---: | --- |
| Admin denials | 9 | Shell 403 shape or authentication before validation (T11) |
| Aggregates | 2 | Go returns voice rows using the approved T3/T14 roster rules |
| Enrollment | 1 | Approved T10 receipt |
| Blank announcement create ID | 1 | Approved T12 rejection |
| CSAT ratings | 3 | Existing goldens use the pre-H5 timestamp |
| Feedback | 11 | Account activity metadata, with privacy memo writes in three cases |
| Unsubscribe writes | 3 | Privacy memo document only |


- The unsubscribe pages use apix verbatim HTML for success and error. The mounted
  vector test checks the status, body, content type and byte length.
- The Captain owns updates to existing Python goldens and approved Go outcomes.
  H5 gives the recorder a case-local CSAT clock. The three CSAT cases were
  re-recorded in scratch in forward and reverse order. Each pair was byte-identical
  and stored `1765368030`. Lanecheck rejects replacements
  of existing `then` outcomes, including recorder-generated ones.
- The shared shell's admin denials and feedback account metadata effects still
  require integration handling. The existing Go roster, enrollment, auth-first
  and announcement error behavior follows the H6 rulings.
- H8 remains pending for release of announcement routes 16 and 17. The serving
  mount keeps `NoNotices` while the shared flag reader is absent.

SECURITY-FINDING: count=1 (redacted — see private tracker SCA-8351)

## Mutation coverage

The focused Go verifier tests cover invalid unsubscribe signatures. Go mutant
scoring remains gated on full replay parity.
