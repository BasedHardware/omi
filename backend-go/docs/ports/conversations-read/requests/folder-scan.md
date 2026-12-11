# Bound folder paging with the existing index order

To the docstore owner. Extend `docstore.GroupScan` with `Offset int` and
`DocumentIDDescending bool`. Retain existing defaults, reject negative offsets, and
reject a combined offset and cursor. Apply the explicitly requested document-ID
direction to the query and cursor. Share the tie-break change with the existing
action-items `docstore-scan-order` request.

The folder list reads by `folder_id`, optional `discarded == false`, and
`created_at DESC, __name__ DESC` (`backend/database/folders.py:345-357`).
The native offset bills skipped index results. One page costs up to
`offset + limit` conversation documents, plus the read fence and at most
`limit` tombstone lookups. The conversation unit will budget the window before scanning.
