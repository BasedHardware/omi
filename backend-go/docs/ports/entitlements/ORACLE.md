# Entitlements Slice 1 oracle

The recorder ran the Python app in the local Firestore emulator at Round 10, `86d97bfbbd99c5d43514f67e66ce273cb5971fe8`. The manifest attributes the registered Python sources to `fbbdf09155de`. Those files match the reader reference `a09850cd62db753029556299a53e7c46a9582b2a`.

| Cases | Recorded behavior |
| --- | --- |
| Paywall and trial | Paywall is disabled. Trial returns the constant metadata and the catalog's 30-question limit. |
| LLM usage and top features | The lower key bound is inclusive. A later non-date key qualifies. Equal totals preserve the first document's order. Summary returns five features. The dedicated route defaults to three and accepts up to ten. |
| LLM validation | Both numeric bounds, noninteger values, the last repeated query value, and an integral decimal query value match Python. Empty summary and rankings have object and array shapes. |
| Total LLM cost | The scan includes old documents and sums the primary `desktop_chat` bucket to six decimals. Null and empty cost values count as zero. Account-specific buckets are excluded. |
| Malformed LLM usage | An invalid token or cost value returns 500 with `text/plain; charset=utf-8` and no writes. The malformed total-cost case names D1 for one metered transaction marker read. |
| Usage history | Four periods, an explicit zone, stored-zone and UTC fallbacks, a month boundary, and a 23-hour day. Yearly buckets use the first day of the local month. All-time buckets use UTC years. |
| Deletion | Every Slice 1 route returns the same 403 and performs no writes when the account is wiping. |

The supplied `ro-prod` observation at `2026-12-11T06:21Z` found `FREE_CHAT_QUESTIONS_PER_MONTH` unset on `backend-p118351b-61730`. This supports R2 and the Basic chat portion of R7 under D4. R7 and the remaining Slice 2 and 3 routes stay gated.

The lane corpus proves first-seen ordering across documents. Round 12 approved lexical ordering for ties inside one document. The summary ranks `late_feature,a,b,c,d` in Go and `late_feature,f,d,e,a` in Python. The dedicated route ranks `late_feature,a,b` in Go and `late_feature,f,d` in Python. The two recorded outcomes and their Go expectations are ready for the captain. [Round 13 fixture handoff](requests/round-13-tied-ranking.md)

P1 is invoked by phone calls. A separate Python emulator probe ran the real subscription and phone profile readers against 15 stored states. All 15 matched the Go contract, and the Python deletion gate returned 403. `TestStoredPlanAndNoWrites`, `TestFencedAndFailedPlan`, and the pure plan tests cover these branches in Go. Round 10 lacks the #28056 writer, so the tests seed its possible stored outputs. [P1 mutation request](requests/p1-mutation-oracle.md)

## Round 12 verification

Integration base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`, harness `58981b0b233a`, Python source `fbbdf09155de`. The OpenAPI slice covers the six registered routes.

| Check | Result |
| --- | --- |
| Lane corpus parity | 30/30 (1.00), 894 comparisons. Zero errors, unexplained differences or cost overruns. |
| Lane corpus comparator self-test | 144/144 detected (100%), plus 8/8 token mutations. |
| Local captain corpus parity | 32/32 (1.00), 1,023 comparisons. Zero errors, unexplained differences or cost overruns. |
| Local captain corpus comparator self-test | 152/152 detected (100%), plus 8/8 token mutations. |
| `make parity-mutate UNIT=entitlements SEED=1` | 14/20 killed (70%), with 11 HTTP replay kills, 3 package-test kills, 0 unbuilt and 0 must-kill survivors. The official 80% gate remains open. |
| Official gate plus separate P1 overlays | 20/20 detected (100%). The six additional kills used the same seed-1 overlays with clean package baselines. |

Reverse-order Python rerecord reproduced all 32 case files and the manifest byte for byte before the Go expectations were applied.

`TestSummaryScansPastFirstPage` detects a broken LLM cursor with 501 in-range documents on Firestore. All six official survivors change P1 rules that the Entitlements routes do not exercise. Their test results can count once the captain enables package-oracle eligibility for that file. [P1 rules oracle request](requests/p1-rules-oracle-eligibility.md)
