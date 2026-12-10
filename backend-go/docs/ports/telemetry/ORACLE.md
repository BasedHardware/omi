# telemetry: oracle

Lane `gp-14-telemetry`, 2026-12-10. Unit `telemetry`, 22 routes.

## State

**The corpus is unrecorded.** The harness (`tools/parity`, `cmd/parityd`, the recorder
`backend/testing/port_goldens`, `parity/units.json`) was not on
`origin/go-port/integration` when this lane reached the oracle step, and was still absent
at the final check (integration head `72203ffa5ca`). So:

- `backend-go/parity/corpus/telemetry/` holds 127 `parity-case/v1` files with `given` and
  `when` written and `"then": null`, `"expect_go": null`, `"python": null`. No `then` was
  typed by hand. No `MANIFEST.json`: the recorder writes it.
- There is no `PARITY` line. `make parity`, `parity-selftest` and `parity-mutate` do not
  exist to run.
- `cmd/parityd/unit_telemetry.go` is not written: it registers through `apitest.Handler`,
  which is a stub on the integration branch.

What stands in for the oracle until it is recorded is parity with Python by generated
vectors, which is a different and narrower claim (below).

## What is compared with Python today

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

127 files, one per case, id `telemetry-<slug>`. Generated once from a script kept out of
the tree; the files are the source from here on. Seeds that are client-telemetry documents
are the documents Python's `plan_batch` wrote (taken from `batch_plans.json`), not typed.

| Rule id | Route | Cases |
| --- | --- | --- |
| `batches` | 1 | 15 |
| `home-rows` | 2 | 4 |
| `aggregates` | 3 | 9 |
| `seal-day` | 4 | 6 |
| `purge-expired` | 5 | 3 |
| `enroll-channel` | 6 | 4 |
| `fleet` | 7 | 7 |
| `feedback` | 8 | 13 |
| `csat-config`, `csat-rating` | 9, 10 | 3, 8 |
| `unsubscribe-page`, `unsubscribe-write` | 11, 12 | 3, 9 |
| `announcements-public` | 13, 14, 15 | 11 |
| `announcements-pending`, `announcements-dismiss` | 16, 17 | 6, 6 |
| `announcements-admin` | 18 to 22 | 20 |

Cross-cutting ids on the same cases: `auth` (19: every route's missing or wrong
credential), `signed-token` (9), and the departures `D1` (5), `T1`, `T2`, `T3`, `T10`,
`T11` (2), `T12`, `T14` (with T3). Every route has a success case; every write has a case
whose recorded `firestore_after` will show it.

**Signed token.** Valid, tampered signature, a valid signature attached to another uid, no
dot, missing, and already opted out. There is no expired class: the token carries no time
(`utils/email/lifecycle.py:23-26`). `telemetry-unsubscribe-write-token-has-no-expiry` sends
the same token with the clock ten years on to record that. Tokens are minted with the key
`test-signing-key` for `uid-test-owner` by `mint_unsubscribe_token`
(`TestUnsubscribeTokenIsThePythonToken` checks Go mints the same bytes).

**What the cases assume of the harness**, to be adjusted mechanically if it differs:

- the test principal `Authorization: Bearer test-admin-key-uid-test-owner` (contracts §9),
  so `ADMIN_KEY=test-admin-key-`; the operator headers `x-admin-key` and `secret-key` carry
  the same key;
- `LIFECYCLE_EMAIL_SIGNING_SECRET=test-signing-key` on both sides;
- `when.query` is a list of `[name, value]` pairs, like `headers`;
- `given.redis` is a map of key to string value (one case: `telemetry-fleet-rate-limited`);
- the deletion marker is `account_deletions/{uid}` with `wipe_status: pending_deletion`.

**Not expressible as a case.** `parity-case/v1` carries a JSON body, so a body that is not
JSON cannot be a case: the malformed-body responses of the routes that read a body and the
NaN literal of departure T9 are asserted by the vectors in `testdata/http.json` and by
`TestBatchBodyWithANonJSONLiteralIsNotJSON` instead. If the harness gains a raw-body field
they become cases.

**Expected to fail against Go when recorded**, and why (none is hidden by `expect_go`):

| Cases | Why |
| --- | --- |
| the five `d1-…`, `t1-…`, `t2-…`, `t10-…`, the two `t11-…`, `t12-…`, `t3-…` | departures named in the DESIGN note; the captain decides each `expect_go` |
| `seal-day-settled`, `seal-day-recent-acceptance`, `seal-day-no-such-day`, `purge-expired-deletes-only-expired`, `purge-expired-nothing-to-do`, `t10-enroll-channel-beta`, `admin-create`, `announcements-create-duplicate`, `t12-admin-create-blank-id` aside, the `admin-update…` and `admin-delete-…` cases with a valid key | Go answers `503` until `requests/docstore-global.md` lands. Not a departure: a gap. T10's `200` is designed, not served yet |
| every `feedback-…` case | only if the feedback route keeps `AuthFirebaseUser` alone (`requests/apix-shapes.md` row 7) |
| operator and admin `…-missing-key`, `…-wrong-key` | body shape is the shell's (`requests/apix-shapes.md` rows 2, 3) |
| `pending-…` with a live notice | none seeded; the notice rule is off in both (`requests/omi-flags-port.md`) |

## Cost table

Firestore reads (R) and writes (W) per request as designed, from the adapter's code. They
are **not measured**: the measured numbers are the `cost` block the recorder and `parityd`
write. `n` events, `u` upload attempts, `d` days, `s` shards, `h` signal hours.

| Route | Python (read from the code) | Go (as built) |
| --- | --- | --- |
| 1 batch | R `1+n+u+d+s+(h..2h)`, W `1+2n+u+d+s+(h..2h)` | the same + R 1 (marker) |
| 1 batch, rate limited | R as above, W 0 | R 2, W 0 |
| 1 batch, stored conflict | R as above, W 1 (rate) | the same + R 1 |
| 3 aggregates over `D` days | R `D` + shards + up to 256 rate documents + 1 + hinted owners | R one per existing day + its shards (a query that finds nothing bills 1); with voice rows + 1 + distinct actors |
| 8 feedback | R 1 to 3, W 1 | R 1 (marker) + 1 to 3, W 0 or 1 |
| 9 CSAT config | R 0 or 1 | R 0, or 2 with a cold cache (marker, document) |
| 10 CSAT rating | R 0 or 1, W 1 | R 2 (marker, rating) + 2 with a cold cache, W 0 or 1 |
| 12 unsubscribe write | W 1 | R 2, W 0 or 1 |
| 13 to 15, 18 lists | R one per matching document | the same, in pages of 500 |
| 16 pending | R dismissals + active announcements | R 1 (marker) + the same |
| 17 dismiss | R 1, W 1 | R 1 (marker) + 1, W 1 |
| 19 get | R 1 | R 1; the collection when no document has that id field |
| 7 fleet | 1 Redis script | 1 Redis script |
| 2, 11 | 0 | 0 |
| 4, 5, 6, 20, 21, 22 | see DESIGN | not built (503) |

The systematic increase is the marker read of each fenced transaction (departure D1). Under
the harness's 5% allowance that one read will show as `cost_over` on single-document
routes; it is the price of D1 and is for the captain to rule on with D1.

## Mutation run

Run by hand on 2026-12-10, through `go test -overlay`, so the tree was never changed.

- **Mutant:** in `internal/api/telemetry/token.go`, `verifyUnsubscribeToken` no longer
  returns on the result of the whole-token `hmac.Equal`; any token whose first half decodes
  to a uid is accepted. This is the brief's "accept a tampered token".
- **Command:** `go test -count=1 -overlay <overlay.json> ./internal/api/telemetry/`
- **Result: killed.** Two tests fail:
  - `TestUnsubscribeRefusesEveryTokenThatIsNotTheMintedOne`: five token classes accepted
    that must be refused (minted with another key, tampered signature, another uid,
    signature of another uid, padding added), each also shown writing an opt-out.
  - `TestHandlersAnswerAsTheFastAPIRoutersDo`: four recorded FastAPI responses differ
    (`200` where Python answers `400`).
- **Unmutated:** the same command without the overlay passes.

Once recorded, the corpus kills the same mutant through
`telemetry-unsubscribe-write-tampered-signature`,
`telemetry-unsubscribe-write-signature-of-another-uid` and
`telemetry-unsubscribe-page-tampered-signature`.

No other mutant was run. `make parity-mutate` is the harness's.
