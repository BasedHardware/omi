# Held speech is released for named accounts only, piece by piece

This sets the provider backlog gate back to `closed` and its rate from 1,000 to 100 pieces an hour: #29773 had set it
to `open` with an empty owner list. It also changes what the gate does when it is opened. Contract:
[Release of held provider speech](../sync-and-recovery.md#release-of-held-provider-speech).

**Who.** Only accounts in `BATCH_PIPELINE_BACKLOG_RELEASE_OWNER_KEYS`, at most 10 while open. An empty list, mode
`all` and the older gate document without a list release nothing. The heartbeat refuses to publish such an open gate,
so the last document goes stale and the gate closes within three minutes. The account must also be on a paid plan; that
lookup now has a two-second limit, because it runs inside the merge transaction.

**What a released piece gets.** A transcript only. Every released piece carries the `backlog_release` mark, whatever
its age, its clock or `ENRICHMENT_MAX_AGE_HOURS`. Two switches decide whether the mark holds:
`BATCH_BACKLOG_RELEASE_HISTORICAL_ONLY_ENABLED` must stay on, and the experiment in `config/held_backlog.py` must be off,
because it can buy a summary for a marked piece. The owner cutoff `backlog_release_started_at` is gone.

**Which piece.** Before, only the head of the queue was judged, and a refused head stopped the account. Now the
release is a lane of its own, opened by the account and not by its front piece. It reads the waiting pieces in capture
order and releases the first one that passes. A refused piece is counted in
`omi_batch_pipeline_backlog_passed_over_total{reason}` and is not changed.

| Reason | Refused when |
|---|---|
| `excluded` | the account or the file is on the exclusion list |
| `deletion` | the account is gone or being deleted, the recording or that part of it was deleted, or a deleted conversation may have held the same speech |
| `hold` | a legal hold on the account, or a temporary or event-based hold on the stored input |
| `no_input` | the stored input is gone |
| `sync_off` | cloud storage is off for the account, or was off for the piece |
| `before_connection` | estimated capture time, older than the account, or nothing shows the wearable was connected by then |
| `recorded` | its sound is already in another recording of the same phone |
| `recent` | uploaded in the last 72 hours |
| `not_ready`, `order` | no result yet, or an earlier part of the same recording is still unfinished |
| `engine` | the account moved to the other engine and this piece does not belong to this log |
| `allowance` | parked until the monthly allowance renews; that path releases it |
| `privacy` | the piece's own privacy state changed or cannot be resolved |
| `locked` | recorded while the account was locked |
| `reach` | older than the gate's reach limit |
| `malformed` | the row has no usable duration, time or input name |

`recent`, `not_ready`, `order`, `engine`, `allowance` and `privacy` can end by themselves. Such pieces are judged again
in a later pass, after the queue was walked to its end: a recent one when its 72 hours are over, the others a day later.
So an upload made during the release can be released too, once it is 72 hours old. Every other reason is final until the
`backlog_release` field is removed from the owner row. A check that cannot be read releases nothing and passes nothing over.

`recorded`: more than a tenth of the piece, or more than two seconds of it, is there already. Two phones can record the
same minutes in different rooms, so another device's audio does not count; an unknown device does. Exact stored spans
are used where they exist, otherwise the whole recording counts. Hidden recordings count too. Nothing in this queue expires, so a
doubtful piece waits.

`deletion`: deleting a conversation erases its row and leaves a marker in `users/{uid}/deleted_conversations`. A marker
holds every piece it cannot rule out. It rules a piece out when the conversation was deleted before the piece was
recorded, started after the piece ended, or started more than 12 hours before it. Three limits, measured on 2026-12-26:
- Markers exist since 2026-10-09. A piece recorded before 2026-10-10 is always refused.
- Markers carry the start only since 2026-12-23. One without a start holds everything recorded before that deletion. The
  creation time does not replace it: about 1% of 7,857 conversations were created over an hour after they started.
- `config/storage_retention_registry.yaml` lists the markers with a 30-day limit, but nothing deletes them today. If that
  starts, a missing marker proves nothing: move `DELETION_MARKERS_SINCE` first, or keep the gate closed.

On 859 trial pieces of 60 accounts this rule alone refuses 351 (41%).

Pieces of the GPU route that were already backlog (uploaded 72 hours or more before the release began) leave only through
the same checks and the same budget. Before, they followed in plain order once the head had left, also after the gate was
closed again. Every newer upload keeps plain order and passes a piece the release left held, with the gate open or closed.

**The exclusion list** is the document `backlog_release/exclusions`: `schema_version` 1, `owner_keys`, `piece_keys`
(`sha256(["owner","piece",generation])`) and `updated_at`. Missing, malformed or older than 24 hours releases nothing.
An operator writes it before each day of a release; nothing in this change writes it.

**Read outside the commit transaction**, seconds before it at most: the account, its legal hold, its recordings, its
deletion markers and the stored input. The markers are read twice: with the first checks, and again last, after the
recordings. A delete writes its marker before the recording goes, so one that lands during the checks is seen. One that
lands after the last read, in the moment before the commit, is not. The gate, the exclusion list, the account's
deletion and the deletion of the piece's own conversation are read inside it.

**When the gate cannot be read**, the commit call remembers that for a minute and skips the release. A listed account waits
that minute; for every other account an empty answer stays an empty answer.

**Limits.** 100 pieces an hour for all accounts together and 2,500 per account. A piece costs about 70 document reads
and one object metadata read.

**Upload status.** While only named accounts are released, `poll_after_ms` of waiting uploads stays at the four to six
hours of a closed release for everyone, so a small start does not make every waiting phone ask more often.

**Before opening.**
1. Every committer runs this version. An open gate is published as `schema_version` 3. The version before this one reads
   that as closed, so an old committer releases nothing.
2. Nobody has started deleting the markers, and the two switches above are as described.
3. The exclusion list is written that day.

**Before a rollback, close the gate.** The version before this one ignores the progress field. GPU pieces these checks
refused then leave in plain order and **without the mark**, so recent ones, or ones with an estimated time, can get
full processing. That happens with a closed gate too, once a release has begun for the account.

**Stop.** Any one of these:
- `BATCH_PIPELINE_BACKLOG_RELEASE_STATE=closed`
- `BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED=false`
- take the account off the list
- let the exclusion list go out of date

**What a stop does not undo.** Released text stays in the new or joined conversation, its minutes stay on the month
they were recorded in, and a joined conversation stays transcript-only until its owner asks for a summary. Progress is
kept in `backlog_release` on the owner row, so a later start goes on after the last judged piece.
