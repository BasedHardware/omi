# Round 14 payment oracle requests

Round 13 integration `4eea163ae93f5d84aabd7a75c7ad367708a26f55`.
Every request preserves the recorded Python `then`. Each `expect_go` below
starts as a copy of that case's `then` and changes only the specified fields.

## D7 read-only GET

For the following cases, set `expect_go.firestore_after` to `{}` and
`expect_go.cost.firestore_writes` to `0`. Keep the recorded read and delete
ceilings, response and ordered provider effects.

| Cases | Python writes that Go omits |
| --- | --- |
| `payments-plans-default-miss`, `payments-plans-no-configured-price-readable` | Default subscription and its privacy memo |
| `payments-plans-legacy-free` | Migration of `free` to `basic` |
| `payments-new-owner-local-currency-refused`, `payments-plans-lapsed-operator`, `payments-plans-existing-usd-customer`, `payments-plans-local-jpy`, `payments-plans-local-mismatch`, `payments-yearly-android-play` | Platform and activity telemetry on authenticated GET |

## Firestore read ceilings

For these cases, set only `expect_go.cost.firestore_reads` to the requested
ceiling. Keep all other fields from `then`.

| Cases | Python reads | Go read ceiling | Reason |
| --- | ---: | ---: | --- |
| `payments-overage-cost-allowance`, `payments-overage-first-week-false`, `payments-overage-first-week-true`, `payments-overage-free-hard-cap`, `payments-overage-question-allowance` | 3 | 4 | Transaction reads the deletion marker in the same snapshot as usage |
| `payments-overage-month-end-exclusive` | 3 | 5 | Transaction marker plus one out-of-month row discarded by the adapter. Replace the five-read ceiling with four after `docstore.GroupScan` supports an exclusive end document key. |
| `payments-plans-currency-refused`, `payments-plans-currency-unavailable` | 2 | 3 | Transaction reads the deletion marker before loading the subscription |
| `payments-referral-byok-mismatch`, `payments-retention-byok-mismatch` | 1 | 3 | Python's BYOK middleware refuses before auth. Go checks the shell deletion marker before BYOK and rereads the marker inside the BYOK snapshot. |

## Referral redirect capture

Set `CheckRedirect` to return `http.ErrUseLastResponse` on the HTTP client in
`backend-go/tools/parity/daemon.go`. `payments-referral-capture` must compare
the original 302, `Location`, and `Set-Cookie`. The stock client follows the
redirect away from loopback and cannot observe those fields. No expectation
change is needed for this case.
