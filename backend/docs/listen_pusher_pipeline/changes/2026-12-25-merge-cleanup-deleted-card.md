# A resumed merge follows what its owner and sync did meanwhile

Contract: [durable lifecycle and deletion](../../capture_speaker_notes_refactor.md#durable-lifecycle-and-deletion).

A manual merge first seals the merged card, then removes its sources. If its worker is lost in between, a later
run finishes the cleanup (`resume_source_cleanup`). If the worker is lost before the seal, the merge is rolled back.
Four cases used to go wrong there:

- **The owner deleted the merged card.** The cleanup gave up, and the sources stayed in the state `merging` with their
  speech. A delete mark on the merged card now means its sources are deleted too, the way a delete from the app is
  accepted: hidden at once, then cut from their recordings and erased by the runner. Under a legal hold they are hidden
  and kept. No "merge completed" message goes out. A merged card that is gone without a mark still keeps its sources.
  So does one that another merge removed: that mark carries `sync_merged_into`, the owner's own delete does not.
- **Sync moved a card's speech to another recording** while the merge was open. `transfer_claims` now also takes the
  recordings from the stored source row, inside its transaction, and the merged card lists every recording where it
  holds a claim. Before, the claim could stay with a source that no longer exists, or the merged card did not list the
  recording, and its delete did not reach that speech.
- **A claim without a start or an end** no longer stops the cleanup.
- **The owner deleted the merged card before the seal.** The rollback handed the sources back, so the deleted words
  returned as the old cards, 10 to 15 minutes later. They are now deleted with the merged card in the same way, before
  the rollback releases them. The rollback removes the merged card without a mark, so a mark is always the owner's.
- **A second try** reads the sources without their transcripts. The erasure of the first one can already have run, and
  its missing words must not keep the second one.
