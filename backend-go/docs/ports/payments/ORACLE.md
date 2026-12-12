# Payments Slice 1 oracle

## Track B4, 2026-12-12

Base `9ff2537e17b`, Python comparison `origin/main` at `8c06ec6afd44`.
All seven GETs are isolated in parityd for replay. The apid serving list
excludes payments even with a demo project. The adapter accepts a disabled
origin or a loopback HTTP stub only. The sole POST calculates a preview.
No GET creates a customer, grants access or persists a billing change.
Referral capture returns a cookie and redirect. Python's default provisioning,
legacy migration and activity writes remain excluded under D7.

| Local check | Result |
| --- | --- |
| `make vet`, `make arch`, `golangci-lint run ./...` | All passed, zero lint issues |
| Race detector, Firestore and Redis required | 40 top-level tests plus 26 subtests passed, zero skipped. Top-level counts were payments 5, paymentstore 13, apid 19 and parityd 3 |
| Comparator self-test | 261/261 mutations across 52 cases, 8/8 token checks |
| Stock replay of frozen Python | 28/49 passed, 21 failed, 916 comparisons, 1 execution error, 15 unexplained differences, 10 cost overruns, zero uncovered rules |
| Seed 1 mutation | 20 generated, scoring blocked by stock replay |
| Ownership from branch base | Payment code commit passed with 0 violations. The separate apid isolation commit requires integration review for main.go and main_test.go, outside the payments file list |

### Current Python and replay differences

The [Round 14 requests](requests/round-14-expectations.md) account for 20
failures. Nine cases omit Python writes (11 field differences), ten exceed
read ceilings and one redirect hits the closed loopback proxy. The referral
unit test checks the first response including its 302, Location and cookie.
No recording or comparator was changed.

The remaining case, `payments-retention-eligible`, supplies only metadata
for the customer. Current `utils/offer_redemption.py` requires a matching
live customer object and metadata. The old recording expects eligibility
and three non-null quote fields. Six isolated checks of current Python
`retention_offer.get_offer` and `offer_redemption.retrieve_subscription`
used in-memory Stripe responses and a same-currency stub. Only the complete
customer qualified (2999 cents, discounted to 1499). The frozen customer,
cancel claim, applied cancel offer, deleted customer and null metadata
all returned ineligible. Re-record against current Python with complete
customer fixtures before cutover. This run did not regenerate Python goldens.

Go also rejects inconsistent stored and returned subscription/customer IDs,
mismatched catalog and expanded price IDs, missing preview references,
negative quotes, overflowing quantity or yearly totals, invalid discount
sums and unrepresentable usage totals. These conservative refusals for
malformed input can differ from Python's arbitrary-precision arithmetic.
A missing stored customer ID leaves only the subscription reference to compare.

### Scope and release blockers

No Go checkout, portal, upgrade, cancellation, webhook, Play writer or
entitlement grant is implemented in this slice. Delivery ordering, replay,
partial-failure recovery and webhook signatures remain unverified. The
[ledger](requests/captain-webhook-ledger-on.md), [directory resolver](requests/captain-g2-by-uid.md)
and [provider cutover](requests/captain-provider-endpoint-cutover.md) dependencies
still apply. Current Python also checks trial eligibility before reactivation
or schedule release. Cancel-flow GET/POST and paywall-decline platform
selection have no corresponding handler among these seven GETs.

## Historical Round 13 results

Round 13 integration `4eea163ae93f5d84aabd7a75c7ad367708a26f55`. Python source
commit `b2f48124e86f7a1e248a677bdd601574bd2c1682`. Frozen harness digest
`64c899de79eb`. Verified 2026-12-11 at 13:44 UTC.

The recorder runs the real Python app with an emulator project per case. The
lane's recorder setup binds Stripe to the harness's loopback provider, points
feature flags at the same emulator project and captures the referral redirect
and cookie directly. The only provider POST is Stripe's invoice preview. The
Go first-week fixtures exercise the scope with the flag unset, true and false,
and retain the stored first-week fields. Payments mounts seven GETs in the
Round 13 demo and replay binaries. Slice 2 and Slice 3 routes stay unmounted.

| Check | Result |
| --- | --- |
| Live Python recording | 49 cases over seven routes, including all 38 Round 13 drafts |
| Reverse recording | 50/50 files identical, including the manifest |
| Stock parity | **29/49 (0.59)**, 1 execution error, 11 unexplained differences, 10 cost overruns, 916 comparisons |
| Diagnostic parity | **49/49 (1.00)**, 0 errors, 0 unexplained differences, 0 cost overruns, 913 comparisons |
| Comparator self-test | **261/261 (100%)**, plus 8/8 JWT comparator checks |
| Official Go mutation, seed 1 | Generated 20 buildable mutants, discarded 3 compile failures. Replay refused to score the mutants because the stock baseline failed. |
| Diagnostic Go mutation, same seed-1 plan | **16/20 (80%)**, 0 must-kill survivors, 0 unbuilt. Replay killed 15 and package tests killed 1. |
| Lane ownership | `lanecheck -unit payments` against Round 13, 0 violations |
| Go build, vet, architecture and lint | Passed, 0 lint issues |
| Firestore and Redis race tests | Passed for `internal/api/payments`, `internal/adapters/paymentstore`, `cmd/apid`, and `cmd/parityd` |

Go now encodes invoice preview forms as the pinned Stripe SDK does, preserving
the full request digest. The offer subscription GETs match the SDK's two retry
attempts for Stripe conflict and server errors. Catalog reads keep their shared
request deadline and single-attempt Stripe policy. Targeted cases cover existing
customer currency, both ways of billing an active JPY subscription, and refusal
of a multiseat yearly switch. The Redis test measures one lookup on a cache miss.

The [Round 14 requests](requests/round-14-expectations.md) list the read budgets,
D7 state changes and redirect handling required to make the stock run green. The
first stock run followed the synthetic referral redirect to the public
`app.omi.me` login page without credentials. Later stock runs block egress with
a closed loopback proxy, so the same case reports one execution error. The
Python recorder captures the original redirect at the app boundary. The
isolated diagnostic applied only the case-specific requests to a scratch copy
and used a compiler overlay to stop the replay client at the first HTTP
response. It used all 49 live Python recordings and the same 20 source mutants
as the stock gate. The committed recordings retain their Python expectations.

The four diagnostic survivors are the Plus allowance env comparison and Play
build env comparison in `mount_payments.go`, the percentage-cohort condition in
`yearly.go`, and the legacy plan-title condition in `plans.go`.

From `backend-go` on the studio, with the local JDK and Firestore tools on `PATH`:

```sh
export PYTHONPATH="$PWD/docs/ports/payments/recorder"
/Users/david/workspace/omi-workspace/bin/omi-heavy run -- make parity-record UNIT=payments
/Users/david/workspace/omi-workspace/bin/omi-heavy run -- make parity-rerecord UNIT=payments
/Users/david/workspace/omi-workspace/bin/omi-heavy run -- make parity-selftest UNIT=payments
# Keep the stock replay client on loopback even when a fixture returns a redirect.
export HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost
/Users/david/workspace/omi-workspace/bin/omi-heavy run -- make parity UNIT=payments
/Users/david/workspace/omi-workspace/bin/omi-heavy run -- make parity-mutate UNIT=payments SEED=1
```
