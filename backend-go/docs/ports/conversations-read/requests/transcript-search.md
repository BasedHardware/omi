# Provide a conversation transcript search client

To the captain. The staged Go tree has no transcript-search index client. Before mounting
search, provide an adapter for the serving index behind
`Find(ctx context.Context, call apix.Call, text string, limit int) ([]Match, error)`.
`Match` carries a conversation ID and segment references. The conversation adapter
must reauthorize each candidate against the deletion fence and current conversation
snapshot before rendering. See `backend/utils/conversations/search.py` and
`backend/database/transcript_search.py` for the Python query and candidate handling.
