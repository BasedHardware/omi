# Review reads

Compared with Python at a4d6bca7aa414e2e053e3770e411cfd0c07fb91c in
`backend/routers/review.py` and `backend/routers/spaces.py`. This package
does not register routes in apid.

## Reads

| D4 status | GET route | Storage and response |
| --- | --- | --- |
| Unit, read-only | /v1/entities?type=project | Scan the first 500 owner workstreams by document ID, then filter by workflow generation and exclude deleted or cancelled projects. |
| Unit, read-only | /v1/review/open-loops | Resolve request zone, profile zone, then UTC. Use the producer's recap day. Fall back one day only for a missing document. Filter empty text after taking three pending cards. |
| ChangesUnit, staging only | /v1/review/changes | Read 31 journal records within 30 days in descending creation and ID order. Project applied, eligible changes from the first 30. Hide a change that names a deleted conversation. Cursor follows physical row 30 even if hidden. |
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

The journal reads the profile only when an applied Dream or agent entry in the first 30 rows needs an audience decision. A change that would be shown costs one more read per distinct conversation it names in `change.refs`, `edits` or `transcript_overlay`: its marker in `deleted_conversations`, read in the same snapshot. A marker left by a merge hides the change too. If a marker cannot be read the page fails. Python never had this check on the journal. The physical boundary and lookahead remain independent of eligibility and of deleted conversations. Rate counters belong to the shared admission policy.
