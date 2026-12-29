# Speaker stores

| Contract | Test |
| --- | --- |
| Signed URL, shared cache, and duration behavior | `TestGCSSignedURLMatchesPythonV4`, `TestProfileReadsSharedCacheAndSignsOnlyMisses`, `TestProfileRedisFailureModes`, `TestStatusHTTPWithFirestoreGateAndRedis` |
| Set pacing, binding receipts, and dismissal counters | `TestPromptTransactionsAndEvent`, `TestShownSkipsReplacedBinding`, `TestConcurrentDismissals` |
| Ignored voice visibility, ordering, and cap | `TestIgnoredVoicesVisibilityOrderAndCap`, `TestConversationVisibilityUsesDefaultPythonFlags` |
| Settings defaults and explicit consent values | `TestSettingsDefaultsAndExplicitFalse` |
| Pin generations, retries, and absence of receipts | `TestPinWritesNoReceiptAndRetryWritesNothing`, `TestPinPersonPublicProjection` |
| Sample removal after person deletion and object ownership | `TestLateSampleRemovalDoesNotRecreatePerson`, `TestRetractionOnlyDeletesFromRequestedPerson` |
| Account gate and legal hold during a removal | `TestAccountGateStopsRemoval`, `TestRemovalHoldsTheEraseGate` |
| Deletion fence after shell admission | `TestDeletionBetweenAdmissionAndMetadataTransaction` |

## Owner writes and sample access

Use the [recording commands](../../api/speakers/README.md#python-replay)
with each unit below. Unpack to a fresh directory per unit. Use the same
local Firestore emulator for recording and replay. The local storage fake
and loopback Go server use the same bucket and object names.

| Archive | Go replay | Behavior |
| --- | --- | --- |
| speakers-extra | TestSpeakerExtras | Main audio URL, extra samples, pin and shown |
| speakers-shown | TestSpeakerShown | Refill, pacing and confirmation stamps |
| speakers-restore | TestSpeakerRestore | Ignored markers and protected assignment receipts |
| speakers-sample | TestSpeakerSample | Delete by index and optional sample ID |
| speakers-unexpand | TestSpeakerUnexpand | Delete by memory and segment |
| speakers-delete | TestSpeakerDelete | Revoke voice authority, then delete the person and samples |
| owner-people-writes | TestOwnerPeopleWrites | Get or create by name and rename with bounded aliases |
| owner-recap-writes | TestOwnerRecapWrites | Recap visibility, share index and deletion |

```bash
./scripts/with-postgres.sh ./scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run 'TestOwner.*Writes|TestSpeaker(Shown|Extras|Restore|Sample|Unexpand|Delete)'
```

Check the MEMORY-READS lines for the per-request Firestore ceiling,
including admission. A normal indexed deletion uses seven reads in both
implementations. A name miss can scan every person. A case-insensitive match
after 205 other people used 211 reads in Go and 212 in Python. Shown stops
after 30 visible rows or 64 skipped rows. Neither language uses SQL here.

GET expand can reconcile learning jobs, so select it only as a mutation.
A name hit can do the same. Both check teaching authority in the transaction
before writing the ledger. Inline and multipart transcripts are covered.
Object lake reads still require a preload client. Recurring profiles get
fresh nonces on removal. Replay verifies their tokens and decrypted payloads,
and compares expiry, changed documents, Redis entries and remaining objects.

No deployment selection changes here. Before enabling these routes, allow
the individual mutations and activity hooks. Check Firestore access to
people and generation, user state, recurring voices, prompt state, learning
jobs, conversation receipts, transcript parts, Home sync and daily summaries.
Keep the people name index and the conversations index on discarded and
descending created_at. Require Redis, ENCRYPTION_SECRET, BUCKET_SPEECH_PROFILES,
object get/list/delete and IAM signBlob. Confirm SPEAKER_AUTO_ENROLL_ENABLED
matches Python. Product event delivery for shown still needs a telemetry
binding before rollout.
