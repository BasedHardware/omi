# Payments Slice 1 frozen recordings

The 49 cases in `parity/corpus/payments` come from the source lane.
This branch has no parity runner. The manifest predates changes to
database/users.py and the payment, new_owner_offer and retention_offer
routers. Keep the original expectations for comparison. Re-recording
and resolving the replay differences remain prerequisites to cutover.

## Historical source lane results, 2026-12-12

Base `9ff2537e17b`, Python comparison `origin/main` at `8c06ec6afd44`.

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
