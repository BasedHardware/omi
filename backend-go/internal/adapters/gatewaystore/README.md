# gatewaystore

Firestore storage for the LLM gateway unit: the keyed-operation claims and sealed results
under `users/{uid}`, and the attempt ledger (`llm_gateway_attempts`, `llm_gateway_user_days`).
It implements the unit's `Operations` and `Ledger` ports. Documents, key derivation and the
sealed result are byte-compatible with `backend/llm_gateway/gateway/idempotency_store.py`
and `backend/database/llm_gateway_accounting.py`.

Every write goes through `docstore.Fenced`: the owner's account-deletion marker is read in
the same transaction, so nothing is written for an account being deleted.

| Rule | Test |
| --- | --- |
| Key version, fingerprint and sealed bytes equal Python's; a result does not open under another operation or owner | `TestKeysAreByteCompatibleWithPython` |
| A committed operation is replayed; its ledger record and rollup are written in the settling transaction; the stored result is sealed | `TestACommittedOperationIsReplayedAndItsLedgerRecordIsWrittenWithIt` |
| An operation with no storable result is held, never claimed again, and its attempt is still recorded | `TestAnOperationWithNoStorableResultIsHeldAndStillRecordsWhatWasSpent` |
| A claim whose holder vanished is held after the pending window; the absent holder may still commit | `TestAClaimThatNeverSettledIsHeldAfterThePendingWindow` |
| Only the holder's token settles; an oversized result is not kept | `TestOnlyTheHolderCanSettleAndAnOversizedResultIsNotKept` |
| A result lives one day; a claim from another environment is refused | `TestAResultExpiresAfterADayAndAClaimFromAnotherEnvironmentIsRefused` |
| A result sealed before a key rotation stays readable while the old secret is the secondary | `TestAResultSealedBeforeAKeyRotationIsStillReadable` |
| Nothing is written for an account being deleted: no claim, result, attempt or rollup | `TestNothingIsWrittenForAnAccountBeingDeleted` |
| An attempt is stored once; a duplicate write changes no rollup; the plan is read in the same transaction | `TestRecordWritesEachAttemptOnceAndAttributesThePlan` |
| Concurrent requests with one key produce one claim | `TestConcurrentRequestsWithOneKeyProduceOneClaim` |

The tests run on the Firestore emulator (`scripts/with-firestore.sh`); there is no fake.

Not written yet: the usage-units annotation on an attempt and the shadow fields of the
rollup (`docs/ports/gateway/requests/usage-units-shadow.md`), and attempts with no owner
(`docs/ports/gateway/requests/docstore-create-unowned.md`).
