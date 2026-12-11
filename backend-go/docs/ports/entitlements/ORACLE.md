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

The corpus places equal-ranked features in distinct documents to prove first-seen ordering. A separate replay of the Round 10 draft with ties inside one document returned `late_feature,f,d,e,a` in all eight Python recordings. Go returned `late_feature,a,b,c,d` in the initial comparison. [Ranking request](requests/same-document-ranking-ties.md)

P1 is invoked by phone calls. A separate Python emulator probe ran the real subscription and phone profile readers against 15 stored states. All 15 matched the Go contract, and the Python deletion gate returned 403. `TestStoredPlanAndNoWrites`, `TestFencedAndFailedPlan`, and the pure plan tests cover these branches in Go. Round 10 lacks the #28056 writer, so the tests seed its possible stored outputs. [P1 mutation request](requests/p1-mutation-oracle.md)

`make parity-rerecord UNIT=entitlements` reproduced all 30 cases and the manifest byte for byte. The OpenAPI slice covers the six registered routes.

| Check | Result |
| --- | --- |
| `make parity UNIT=entitlements` | 30/30, score 1.00. Zero unexplained differences and read-cost overruns. |
| `make parity-selftest UNIT=entitlements` | 144/144 comparator mutations detected. |
| `make parity-mutate UNIT=entitlements` | 10/20 source mutants killed with seed 1. The 80% gate failed. Zero must-kill survivors. |

Separate Go plan tests killed all nine P1-only survivors with the same seed-1 overlays. The tenth survivor changes `strconv.ParseFloat`'s bit size from 64 to 65, which leaves its float64 parsing unchanged. [P1 mutation request](requests/p1-mutation-oracle.md)
