# gatewaypolicybridge

`Load` verifies the embedded policy with `gatewaypolicy.Load` and checks its SHA-256
against `compiledDigest`. Review route and rate changes before updating that pin
with a new export. A bad document or switch returns an error and an `Unavailable`
resolver. The binary aborts startup on that error.

The bridge selects the serving route, translates eligible transitions, plans cache
fields and output limits, and prices provider receipts. The gateway owns caller
authentication, cache key scoping, deadlines, dispatch and ledger writes. The
binary configures only OpenAI. Other providers require explicit wiring and are
refused when absent. No Redis operations are required for these routes.

| Behavior | Test |
| --- | --- |
| Closed on absent or changed policy | `TestInvalidOrUnpinnedExportRefusesAllRequests` |
| Shadow rollout, fallback classes and attempt caps | `TestRolloutAndFailureEligibility` |
| Flex eligibility and Standard reserve | `TestFlexReserveCredentialsAndDeadline` |
| Tier, payer and indeterminate usage | `TestPriceUsesReportedTierAndPayer` |

The compiled policy cases in `cmd/gatewayd` build the binary's unit with loopback
provider stubs, the local apix HTTP handler and the Firestore emulator. They do not
enable the production shell.
