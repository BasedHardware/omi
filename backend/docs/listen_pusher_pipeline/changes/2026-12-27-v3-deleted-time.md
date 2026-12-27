# The time of a deleted conversation

A delete marks what the conversation had of each of its recordings (`deleted_spans`). The builder now also
plans every recording without the time of the deleted conversations around it
([`conversations_v3_deleted_time.py`](../../../database/conversations_v3_deleted_time.py)):

- **Lines** that meet the time between the marker's `created_at` and `finished_at` go to no card. So does a
  line that lies wholly within 10 seconds beside it, when its recording also speaks inside and is not one of
  the conversation's own: two devices time the same words differently.
- **Time.** No card claims it. Playback leaves it out, and text that comes later for it is checked again.
- **Everything else** in the recording is planned as usual. The recording leaves the queue. There is no hold,
  so there is no end of a hold and nothing waits for one.
- **A live card keeps what it has.** Lines that it claims stay with it, also inside that time.

`deletion_metadata` keeps `finished_at`, and `v3_derived` when the builder made the conversation from speech.
The card of a Finish without speech does not get it: another recording can have words in that time. A marker
without an end was written before this change. For the conversation's own recordings the end of their
`deleted_spans` is used, so an incomplete mark no longer brings it back. For other recordings the save is
refused by the id, as before (`target_deleted`). The times of a merged conversation come from one of its
sources, so they leave nothing out.

A delete between the load and the save changes the plan's ids or its rows, the save is refused, and the next
pass leaves the time out.

**Reads.** One range query on `created_at` for each stretch of speech that a pass loads, twelve hours back.
Its index is the automatic one. Six fields of each marker are read. A pass without lines reads nothing.

**Nothing is erased or marked by this.** The recordings keep their lines and their sound. An approved
[removal of a mistaken marker](../../runbooks/conversations-v3.md) with a new pending mark plans them again.

**Signal.** `omi_conversations_v3_deleted_time_lines_total{place="inside"|"beside"}` counts lines of finished
recordings, once per save that takes them off the queue. `target_deleted` should fall.

**Rollback.** Older code ignores the two marker fields and plans the time again, refused by id as before.
Recordings that this version took off the queue stay off it.
