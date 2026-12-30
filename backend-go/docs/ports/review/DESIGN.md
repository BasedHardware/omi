# Review reads

Compared with Python at a4d6bca7aa414e2e053e3770e411cfd0c07fb91c in
`backend/routers/review.py` and `backend/routers/spaces.py`. This package
does not register routes in apid.

## Reads

| D4 status | GET route | Storage and response |
| --- | --- | --- |
| Unit, read-only | /v1/entities?type=project | Scan the first 500 owner workstreams by document ID, then filter by workflow generation and exclude deleted or cancelled projects. |
| Unit, read-only | /v1/review/open-loops | Resolve request zone, profile zone, then UTC. Use the producer's recap day. Fall back one day only for a missing document. Filter empty text after taking three pending cards. |
| ChangesUnit, staging only | /v1/review/changes | Read 31 journal records within 30 days in descending creation and ID order. Project applied, eligible changes from the first 30. Hide a change whose source conversation is deleted, and leave out quoted speech that may be from one. Cursor follows physical row 30 even if hidden. Read up to ten such pages while every row is hidden. |
| ChangesUnit, staging only | /v1/spaces/{sid}/changes | Check personal space and active owner in the directory. Read the cell floor, head, epoch, feed and current rows in a read-only repeatable-read transaction. |

## Writes

No domain writes or provider calls. Keep both change feeds out of the serving
allowlist pending Python replay. Their fixtures contain inputs only. Keep all
other routes on Python, including GET /v1/review/items, GET /v2/review/items
and GET /v1/entities/{entity_id}/page, which can publish offer receipts.
Answers, corrections, undo, redo, space mutations and cursor acknowledgements
also write state.

## Implicit state

Disabled Review returns 404 and disabled Spaces returns 503 before auth.
Enabled reads use the authenticated UID, deletion gate and shared rate counters
(120/hour for Review, 600/minute for Spaces). Open loops have a separate flag
that yields empty cards. The caller supplies the clock, encryption secret,
recap cohort, Dream eligibility and database connections.

## Crash and race table

| Event | Result |
| --- | --- |
| Deletion races Firestore admission | Check the owner marker in the same snapshot as the data. Journal gate loss returns retryable 503. |
| Journal cursor missing or expired | Return 409. No checkpoint advances. |
| Cell cursor outside retained history | Return 425 with epoch and the violated boundary. |
| Purge races the cell snapshot | A committed snapshot may finish. The next request checks enrollment again. |
| Response interrupted | Retry the same GET. No domain effect needs recovery. |

## Read-only admission and cost

The journal reads the profile only when an applied Dream or agent entry in the first 30 rows needs an audience decision. The profile is read at most once per request. The physical boundary and lookahead remain independent of eligibility and of deleted conversations. Rate counters belong to the shared admission policy.

The released app offers no next page below an empty one. When every row of a page is hidden and more rows follow, the same request reads the next page, up to ten pages (310 journal reads), and then returns the empty page with its cursor.

## Deleted conversations

Go reads `deleted_conversations` in the snapshot that reads the journal: one read per distinct conversation per page, only for rows that would be shown. A failed marker read answers the retryable 503 of the deletion gate. An ID that Firestore cannot store (`/`, `..`, `__x__`) names no conversation and is not looked up.

- One deleted conversation hides a change that names it in `change.refs`, `edits`, `transcript_overlay` or `memory_hygiene.edit.evidence`, because the row can quote any of them.
- A change shows the words of each memory it rewrote, merged, retired or superseded and of the newer memory stored next to it (`before`, `memory_hygiene.before`). Each of these memories is judged by itself: the change is hidden when one of them has a deleted conversation and none left.
- Task, person, entity and some memory changes quote speech (`change.context`) without storing which conversation it is from. When a conversation got a deletion marker since the change was made, Go shows such a change without `context`, `reason` and the source title and date in `diff`. The time of the change is taken a day early, because a cleanup reads its conversations before it writes. A `deleted_at` that is not a time counts as later. One more read per page finds the newest marker, only on a page with such a row. Without a later marker the row is complete. The stored row is not changed.
- A change that shows a task (in `change.refs` or `edits`) is hidden when the task's conversation is deleted. Deleting a conversation removes its tasks, so a change whose task is gone is hidden when any conversation got a marker since. One read per distinct task on the page.
- Undo goes with the row. After a hidden `merge_conversations` the hidden duplicate stays hidden, and after a hidden `vocabulary` change the term stays active.
- A marker does not say who removed the conversation. Merges leave one on the conversation they merge away, and so does the automatic removal of an empty recording. Each of them counts as deleted.
