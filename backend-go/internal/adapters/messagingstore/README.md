# messagingstore: the messaging cleanup's rows in Firestore

Implements `messagingmaint.Store` on `internal/platform/docstore`, over the collections the
Python backend writes (`backend/database/messaging.py`). The tests need the Firestore
emulator (`scripts/with-firestore.sh`); the vector and two-runner tests also need Postgres.

| Pass | Scan | Delete |
| --- | --- | --- |
| proofs | `channel_link_proofs` where `expires_at <= now`, by `expires_at`, path | `channel_link_proofs/{id}` and `users/{uid}/channel_link_proofs/{id}` in one `docstore.Fenced(uid)` |
| identities | `channel_identities` where `active == false` and `last_inbound_at <= cutoff`, by `last_inbound_at`, path | re-read, mark `cleanup_pending`, delete descendants while the mark holds, delete the document last (`docstore.InTree`) |
| inbox | group `inbox` where `status == done` and `done_at <= cutoff`, by `done_at`, path | the one row, only at `channel_identities/{id}/inbox/{row}` (`docstore.InTree`) |
| waitlist | group `channel_waitlist` where `expires_at <= now`, by `expires_at`, path | `users/{uid}/channel_waitlist/{channel}` in `docstore.Fenced(uid)` |

## Rules and the test for each

| Rule | Test |
| --- | --- |
| A scan returns rows oldest first, ties by path, and resumes after a cursor without repeating or skipping | `TestCandidatesAreOldestFirstAndResumeFromACursor` |
| Each pass scans exactly what its stored filter matches, with the facts its rule needs | `TestEachPassScansOnlyWhatItsStoredFilterMatches` |
| A proof pair or waitlist entry of an account being deleted is kept and reported, and nothing of that account is written; a cancelled deletion gives the rows back (MM-D1) | `TestProofAndWaitlistOfADeletingOwnerAreKeptAndCounted` |
| A proof with no usable account is kept as malformed (MM-D2) | `TestAProofWithoutAUsableOwnerIsKeptAsMalformed` |
| The purge re-reads the identity: recent, linked, with a running row or gone, it is kept unmarked; otherwise the whole subtree goes | `TestPurgeRechecksTheIdentityAndRemovesItsWholeSubtree` |
| A purge interrupted after a mark or page can finish on retry | `TestAnInterruptedPurgeIsFinishedByTheNextCall`, `TestPurgeRetryAfterAnUncommittedPage` |
| The mark and a sender's timestamp update serialize, and only one concurrent purge removes the tree | `TestPurgeAndInboundWriterSerializeOnTheIdentity`, `TestTwoPurgesOfTheSameTreeRemoveItOnce` |
| A purge stops, deleting nothing more, when the identity was created again without the mark (MM-D3) | `TestPurgeStopsWhenTheIdentityWasRecreated` |
| An inbox row is deleted alone, and only under an identity | `TestAnInboxRowIsDeletedAloneAndOnlyUnderAnIdentity` |
| A caller without a live guard reads nothing and deletes nothing | `TestAnEndedGuardReadsAndDeletesNothing` |
| A scan the store refuses is a classified failure that is not retried | `TestAScanTheStoreRefusesIsClassifiedAsRejected` |
| On every vector, what survives and what is counted equals what Python's `MessagingStore.cleanup` did on the same documents and clock | `TestCleanupMatchesPythonOnEveryVector` |
| Two runners of one tick delete each row exactly once on real workers and real documents (MM-D6) | `TestTwoRunnersOneTickDeleteEachRowOnce` |

## Vectors

`testdata/cleanup_vectors.json` is read by both runtimes. `given` and the clock are authored;
`then` is written only by `testdata/record_python.py`, which runs the real Python cleanup on
the emulator; `expect_go` is set only by the swarm's captain. A vector that names a
`departure` and has no `expect_go` is reported as `unexplained` in the test's `PARITY` line,
not failed and not hidden. `docs/ports/scheduled-jobs/ORACLE.md` has the commands.
