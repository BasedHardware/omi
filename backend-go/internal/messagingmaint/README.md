# messagingmaint: the messaging retention cleanup

A job kind, `messaging_cleanup`. Once per tick (an hour) it deletes four classes of
content-free rows the messaging channels leave behind: expired link proofs, identities of
unknown senders silent past the retention, completed inbox rows past the retention, and
expired waitlist entries. It replaces `MessagingStore.cleanup`
(`backend/database/messaging.py`) and `backend/utils/messaging/maintenance.py`. The design,
its crash and race table and its departures from Python are in
[`docs/ports/scheduled-jobs/DESIGN.md`](../../docs/ports/scheduled-jobs/DESIGN.md).

## Shape

| File | Holds |
| --- | --- |
| `rules/` | What may be deleted, as functions of values: the retention floor, the cutoff, one verdict function per pass, the per-pass budget |
| `unit.go` | The kind's declaration, the tick and job key, `Decide` (which rule a candidate gets), the receipt and its stored shape |
| `ports.go` | The one port, `Store`, and its contract |
| `service.go` | `Admit` (one job per tick) and the queue handler `Work` and `Exhausted` |

`internal/adapters/messagingstore` is the Firestore `Store`. `cmd/maintd` wires both and runs
one tick to completion. The job's tenant is `system:messaging-maintenance`: the cleanup
works across accounts, so the job belongs to none, and every write for an account is fenced
on that account in the store.

## Rules and the test for each

Pure rules are tables in `rules/rules_test.go` and `unit_test.go`. Handler rules run on real
workers against Postgres through `internal/queue/queuetest`, in `service_test.go`, with an
in-memory `Store`; the Firestore behaviour is tested in the adapter, on the emulator.

| Rule | Test |
| --- | --- |
| A retention under 7 days cannot be constructed; unset means 30; a set value must be a whole number | `TestRetentionRefusesAnythingBelowTheFloorOfSevenDays`, `TestParseRetention` |
| The cutoff is whole days before now and is never inside the floor window | `TestCutoffIsWholeDaysBeforeNowAndNeverLessThanTheFloor` |
| A proof is removed once expired (inclusive), and kept as malformed when it names no account | `TestProofVerdict` |
| An identity is removed only when inactive, unlinked, silent since the cutoff (inclusive) and without a running inbox row | `TestIdentityVerdict` |
| An inbox row is removed only when done, completed at or before the cutoff, and under `channel_identities/` | `TestInboxVerdict` |
| A waitlist entry is removed once expired, and only at `users/{owner}/channel_waitlist/{channel}` | `TestWaitlistVerdict` |
| A pass removes at most `Limit` rows and looks at at most `Examine`; a page is never larger than what may still be removed | `TestBudget` |
| Verdicts and dispositions are closed sets, one disposition per verdict, and an unknown verdict never removes | `TestVerdictsListsEachVerdictOnce`, `TestEveryVerdictHasItsOwnDisposition` |
| A tick is the UTC hour: two runs in one hour are one job | `TestTickIsTheUTCHourSoARetryInTheSameHourIsTheSameJob` |
| Every tick's job is in one ordered lane and starts at the proofs pass | `TestNewJobPutsEveryTickInOneOrderedLaneStartingAtProofs` |
| Only a tick is a readable input | `TestInputRejectsAnythingButATick` |
| Each pass is a declared step; the adapter's causes are declared with the kind | `TestDeclarationListsEveryPassAsAStepAndTheAdaptersCauses` |
| Each pass applies its own rule to the scanned facts, against now or the cutoff as the pass requires | `TestDecideAppliesThePassRuleToTheScannedFacts` |
| The receipt holds counts and times only, and round-trips | `TestReceiptRoundTripsAndHoldsOnlyCountsAndTimes`, `TestStoredOnlyAcceptsAReceiptOfAnAttemptAboveTheFloor` |
| A service cannot exist without a store, a clock and a budget | `TestNewRefusesAServiceWithoutAStoreAClockOrABudget` |
| A run that finds nothing still leaves a receipt: every pass recorded with zeros (MM-D5) | `TestAnEmptyStoreLeavesAReceiptOfZeros` |
| Each pass removes what its rule allows, never asks the store to remove a row the rule keeps, and counts what it keeps by reason | `TestEachPassRemovesWhatItsRuleAllowsAndCountsWhatItKeeps` |
| Kept rows at the head of the order do not stop a pass; a pass that only keeps stops at the examine budget (MM-D4) | `TestKeptRowsAtTheHeadDoNotStarveThePass`, `TestAPassThatOnlyKeepsStopsAtTheExamineBudget` |
| A retry resumes at the pass that failed, finished passes do not run again, and the receipt adds up (MM-D5) | `TestReceiptAddsUpAcrossARetryThatResumesAtTheFailedPass` |
| A pass that stops before the end records its position (a time and a count of rows kept at it, never a path); a retry and the next ticks continue there, and a pass that reached the end starts over, so a kept prefix larger than `Examine` cannot starve later rows (MM-D4) | `TestAKeptPrefixPastTheExamineBudgetDoesNotStarveLaterTicks`, `TestPositionsSurviveAParkedAndAMissedTick`, `TestStoredRefusesACorruptPositionAndAcceptsAReceiptWithoutOne` |
| A store failure parks the job with a declared cause, at the pass that failed, and nothing later is removed (MM-D7) | `TestStoreFailuresMapToDeclaredCauses` |
| An unreadable job parks instead of looping, and removes nothing | `TestAnUnreadableJobParksInsteadOfLooping` |
| Two runners of one tick admit one job; one runner works it; the next tick waits behind it; the store never sees two callers (MM-D6) | `TestTwoRunnersOneTickSweepOnce` |
