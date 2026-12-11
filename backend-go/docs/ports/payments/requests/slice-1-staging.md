# Payments Slice 1 staging

Base: Round 11 integration `f310f4d4638f`. Python route comparison: `origin/main` at `dd00a6c55f0f`.

| Rule | Route | Python entry point |
| --- | --- | --- |
| `payments.plans`, `payments.currency` | GET /v1/payments/available-plans | `backend/routers/payment.py`, `_get_available_plans`, `_localize_available_plans` |
| `payments.overage` | GET /v1/payments/overage-info | `backend/routers/payment.py`, `get_overage_info_endpoint` |
| `payments.yearly` | GET /v1/payments/yearly-switch | `backend/routers/yearly_switch.py`, `get_yearly_switch_endpoint` |
| `payments.new-owner` | GET /v1/payments/new-owner-offer | `backend/routers/new_owner_offer.py`, `get_new_owner_offer_endpoint` |
| `payments.retention` | GET /v1/payments/retention-offer | `backend/routers/retention_offer.py`, `get_retention_offer_endpoint` |
| `payments.referral` | GET /v1/users/me/referral, GET /r/{code} | `backend/routers/referrals.py`, `get_referral_link`, `capture_referral` |

`payments.auth` and `payments.deletion` cover shared admission. F1 remains classified SUB. S2, S3 and S4 are gated.

## Register at integration

1. Regenerate `cmd/apid/units_gen.go` with `go run ./tools/mountgen ./cmd/apid`. Check the shell's G1/G2 readiness before making the route available. S1 uses its own read-only BYOK check for the four full-auth routes, including referral issuance. P1 and P2 are BYOK recovery routes.
2. Add `"payments": mountPayments` to the `cmd/parityd/main.go` registry. Add the seven routes, nine rule IDs from the corpus, the lane-owned paths from Round 11 and the Python source paths to `parity/units.json`. Include the routes' transitive billing config, provider and database readers in `python_sources`. The Python policy inventory at the reference commit lacks the two payment catalog/overage GET entries. Record their policies before enforcing inventory equality.
3. Point Python's `stripe.api_base` at the recorder's loopback stub, and set the same synthetic Stripe key, price IDs, referral secret/base, storefront table, Play build gate and offer config that the Go parity mount uses. Direct the experiment flag database and private cohort reads to the emulator fixtures. Match Stripe list/expand query parameters and the form-encoded invoice preview. Capture `Location` and `Set-Cookie` with redirect following disabled for R2.
4. Run `make parity-record UNIT=payments`, `make parity-rerecord UNIT=payments` and `make parity UNIT=payments`. Only the recorder fills `then` and the manifest. The staged fixtures are candidate inputs. Where Python provisions or migrates a subscription, writes auth/PostHog telemetry, or fills a shared cache, pin D7's Go zero-write observation. Confirm provider POST effects are limited to `/v1/invoices/create_preview`. Record and resolve the Python-vs-Go effect and read-cost differences before shadow comparison.

## Read-side boundaries

- The adapter uses gp-27's exported parse and valid-plan rules through the payments-owned port. The revision hash has no reader in S1. First-week state is carried untouched under all three flag settings. Python consults the flag when writing entitlements, so S1 has no runtime dependency on it.
- The Stripe library is outside the pinned module's dependency set. The draft uses a typed Stripe HTTP read client with Python's `2024-11-20.acacia` API version, bounded calls, and a 24-second catalog route ceiling. Existing expanded-price Redis entries are read in Python's key format. A miss goes to Stripe and leaves Redis untouched. Confirm the configured Python list budget and provider call count during cutover.
- The existing transactional scan exposes an inclusive start document key. Monthly usage stops at the next UTC month in memory and can read up to seven extra rows on the final page. An exclusive end document key in `docstore` would remove this read-cost difference.
- Check `paymentstore`'s read snapshot and the shell deletion gate target the same plane before enabling traffic. A Go unit and the Python routes remain independently staged until the Captain's parity and routing gates pass.
