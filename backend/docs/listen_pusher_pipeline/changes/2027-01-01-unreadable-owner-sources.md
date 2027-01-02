# Unreadable conversations on owner lists

When source verification identifies an unreadable conversation, the
[owner task list](../conversations-v3.md#day-pagination-and-reconcile-reads)
withholds dependent tasks, including those pointing through redirects.
The verified subset carries `truncated: true`, `has_more: true` and
`X-Omi-List-Truncated: true`. A shared read failure still fails the page.

The task ID census, memories and daily summaries keep returning 503 for
unreadable sources. Released clients can remove cached rows missing from a
successful response. The warning for that check records only the reason and
the number of unreadable sources.

`tests/unit/test_owner_list_sources.py` exercises the four HTTP routes.
`tests/integration/test_reader_source_state.py` covers damaged recording evidence
on loopback Firestore. Revert this change to restore whole-page failure for the
task list. There is no flag or migration.
