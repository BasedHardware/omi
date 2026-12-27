# A card's delete mark and its recordings change in one commit

A vendor send looks at the recording to learn that part of it was deleted. The delete used to write its mark
first and cut the recording in a later transaction. An accepted delete, which waits for the account gate or for
the end of a legal hold, cut nothing until its erasure ran. In between, the recording did not show the delete.

- **Delete under the account gate** (`record_deletion`): the mark, the row's hidden flag, `deleted_spans`, the
  released claim and the purge obligation are one transaction. It also reads the legal hold. The gate already keeps a
  hold from landing, so this covers a caller that has no gate. Recordings are read without a lock, and each write
  holds only if its recording has not changed since. Speech that lands first makes the delete start over, and it never
  waits.
- **Accepted delete** (`accept_deletion`): the mark commits with `send_blocked_spans` on each recording, a list of
  `conversation_id`, `start` and `end`. It is appended, so it needs no repeat when speech lands first. Claims and
  `deleted_spans` do not change, because the builder may trim a neighbour around a cut and a hold can be placed
  right after the delete was accepted.
- **Erasure**: the runner writes the cut and lifts the block in one transaction. If it stops before that, the
  block stays. A merge that moves the claim to another card lifts the block in the same transaction. It
  refuses a merged card that has a delete mark itself. A resumed merge moves the claims before it removes its sources,
  and passes over a listed recording that is already erased, which would otherwise stop it for good.
- **A recording at the document size limit** has no room for either. The mark commits alone, so the card disappears,
  and the cut stays owed. The app's cascade delete then answers 204 as an accepted delete, and so does every repeat.
  Its runner fails and returns every ten minutes until the cut fits, and the card's row stays until then. A delete
  that has no runner (without cascade, or from the developer API) still answers 500 with the mark kept.
- **A card or source at the document size limit** has no room for the hidden flag. Its commit drops the title and the
  words, which are erased next anyway. While a legal hold is active, or cannot be read, it changes nothing instead
  and counts `held`. The runner asks again an hour later.

Only the vendor send check may read `send_blocked_spans`, and sync custody refuses to move claims or redirect a
recording that has one, as it does for `deleted_spans`. Python sends already refuse a claim whose conversation
has a delete mark. User exports leave the field out.

A delete that keeps losing to other writers stops after about 5 seconds, writes nothing and answers
409 `account_gate_busy`, which released apps retry. `omi_conversation_delete_commits_total{path,outcome}` and
`omi_conversation_delete_conflicts_total{path}` count this. The `backend` service is scraped for both.

The alert `omi-conversation-erasure-overdue` fires when a delete of any day still owes its erasure, or the cut of a
full recording, three hours after it was first owed. A runner starts within 15 minutes and tries again every ten, so
about 16 tries have failed by then. The dispatcher scans the queue once a minute and counts it in
`omi_sync_conversation_erasure_passes_total{result,reason}`. A job that waits for a legal hold does not fire it: a scan that finds
only those counts `held`. A repeated delete does not make the job younger.

Not covered: a held delete without cascade has no runner, so its block stays until Support finishes the erasure.


For `hop_limit`, find the job by `last_outcome` and follow the source's `sync_merged_into` links.
Only an authorized operator may shorten a verified chain. In a Firestore transaction, reread the chain,
check that no merge is active and that the final owner lists the source, then point the first hidden
row directly at that same owner. Leave the job for the next retry. If ownership is unclear, escalate
without writing. Never remove a link or a deletion mark to clear the alert.
