# Unreadable conversations on owner lists

An unreadable recording behind one synced conversation could fail the entire
memory page. The [owner lists](../conversations-v3.md#day-pagination-and-reconcile-reads)
now use the IDs identified by source verification to withhold dependent records.
They also withhold redirects to an unreadable target. On `GET /v3/memories`,
`GET /v1/action-items` and `GET /v1/users/daily-summaries`, a verified subset
carries `X-Omi-List-Truncated: true`. A truncated memory page omits the next
cursor. Retry before reconciling missing records. The task ID census still
requires a complete answer because clients remove missing tasks locally.

Shared read failures still
fail closed. The existing fallback metric records `source_verification` to
`verified_subset` without source IDs or content.

`tests/unit/test_owner_list_sources.py` exercises the four HTTP routes.
`tests/integration/test_reader_source_state.py` covers a damaged recording and
a memory with both healthy and unverifiable evidence on loopback Firestore.
This ships with the backend without a flag or migration. Revert the change to
restore whole-page failure.
