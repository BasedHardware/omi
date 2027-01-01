# A delete that stops half way is finished later

`DELETE /v1/conversations/{id}` and the developer API's delete write the deletion record first and
erase the rest inside the request. If the request stopped in between, nothing knew that the rest was
still owed.

Now the deletion record and what the delete still owes are one commit
([`record_deletion`](../../../database/conversation_tombstones.py)). The row is due 15 minutes later,
after the request's own limit. A request that finishes removes it. Otherwise the erasure runner repeats
the same steps under the account gate and the legal hold check. Every step can run twice.

| Delete | Owed in | The runner erases |
|---|---|---|
| app, `cascade=true` | `conversation_erasure_jobs` | conversation, audio, memories, tasks |
| app, default | `conversation_partial_erasure_jobs` | conversation, audio |
| developer API, default | `conversation_partial_erasure_jobs` | conversation, audio |
| developer API, `cascade=true` | `conversation_partial_erasure_jobs` with `retract_memories` | conversation, audio, memories |

Merges and clean-up jobs owe nothing here. Deletes from before this change are not touched.

An audio purge that fails after the 204 of a cascade delete is now tried again 15 minutes after the
deletion record, not 10 minutes after the purge was owed.

## Mixed versions and rollback

The deletes that keep the tasks have a collection of their own because an older runner erases memories
and tasks for every row in `conversation_erasure_jobs`. An older dispatcher does not read the new
collection, and an older task handler drops the unknown kind `partial_erasure` without touching
anything. After a rollback the rows wait and are finished once this version serves again.

## Daily count

Once a day one process compares the deletion records of a full day, up to two hours ago, with the rows
they name. `omi_conversation_delete_leftovers{state}` is the number still stored: `visible`, or `hidden`
when the row is marked deleted. `omi_conversation_delete_leftovers_checked` is how many records it
compared and `omi_conversation_delete_leftovers_observed_at_seconds` is when. Legal holds, raw
recordings and merge sources are left out. The count changes nothing.

## Verification

[Interrupted deletes](../../../tests/unit/test_interrupted_delete.py) and
[accepted deletes](../../../tests/unit/test_conversation_delete_accept.py).
