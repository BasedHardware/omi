# Count P1 rule tests in the mutation gate

Round 12 `1961f51dd5922cf59c8846f17ddfb2c3e11849f0` selects six seed-1 mutants in `internal/api/entitlements/rules/plan.go`. They change the subscription and referral rules called by `entitlementstore.Plans.Plan` for Phone Calls. The six Entitlements HTTP parity routes do not call that port. `tools/mutate.secondaryOracle` assigns test packages only to adapter and apid mount files, so these six mutants receive no package oracle and survive the official run.

Ask Wave 0 to admit this P1 rules file to the package-test oracle for non-must-kill mutants after HTTP replay. Prefer registering `./internal/api/entitlements/rules` for the exact file. Keep the existing replay requirement for must-kill mutants and HTTP behavior. Add the integral decimal expiry assertion from `TestStoredPlanAndNoWrites/legacy-wire-types` to `TestValidPlan` so the one rules package covers all six.

Each row below failed a named Go test using the exact seed-1 overlay after a clean run of its package. These are separate observations outside the official gate.

| Mutant | Behavior changed | Named failing test |
| --- | --- | --- |
| `02`, line 177 | Validation of populated optional limits | `TestValidPlan/valid_partial_limits` |
| `03`, line 242 | Float limit at the signed integer boundary | `TestValidPlan/minimum_float_limit_is_out_of_range` |
| `08`, line 306 | Reading the start of paid referral coverage | `TestReferralWindowAndCoverage` |
| `11`, line 311 | Checking whether paid coverage contains the current time | `TestReferralWindowAndCoverage` |
| `15`, line 246 | Parsing stored subscription booleans | `TestValidPlan/active` |
| `18`, line 235 | Accepting integral decimal spellings of stored expiry | `TestStoredPlanAndNoWrites/legacy-wire-types` |

After wiring eligibility, rerun `make parity-mutate UNIT=entitlements SEED=1` against the 30-case Round 12 corpus. Require at least 16 of 20 kills, zero unbuilt mutants and zero must-kill survivors. The [Round 13 fixture handoff](round-13-tied-ranking.md) can then expand the corpus to 32 cases.
