# Request: a conversation view for the folders unit

To: `gp-00-captain` (for the lane that ports the conversations unit). From: `gp-19-folders`.

**What.** An implementation of the port `folders.Views` (`internal/api/folders/ports.go`):

```go
type Views interface {
    // One returns the conversation as the product serves it by id, or
    // *folders.ConversationNotFoundError when it is absent, still a recording, or cannot
    // be rendered.
    One(ctx context.Context, call apix.Call, conversationID string) (folders.View, error)
    // InFolder returns one page of a folder's conversations, newest first, redacted for a
    // list, without the rows the wire model refuses.
    InFolder(ctx context.Context, call apix.Call, folderID string, page folders.Page) ([]folders.View, error)
}
```

`folders.View{Body any}` carries the conversations unit's own wire value; the folders unit
never looks inside it.

**Why.** Two of the nine folder routes return conversations:
`PATCH /v1/conversations/{conversation_id}/folder` returns
`{"status":"ok","conversation":<Conversation>}` and `GET /v1/folders/{folder_id}/conversations`
returns `[<Conversation>]`. Rendering a conversation is the conversations unit's contract
(`backend/database/conversations.py:815-860,2493-2511`, `utils/conversations/transcribing_hold.py:315`,
`utils/conversations/render.py:332`, `models/conversation.py`), about 2,000 lines of Python
that a second unit must not copy (contracts §1: one unit, one directory).

**Exact behaviour needed.**

- `One` is `read_product(conversations_db.get_conversation, uid, id)`
  (`routers/folders.py:182,196`): the full by-id read; "not found" when the row has a truthy
  `recording`, when the transcript blob is absent, or when protected content cannot be opened.
- `InFolder` is `folders_db.get_conversations_in_folder` followed by
  `transcribing_hold.project`, `redact_conversations_for_list` and per-row
  `Conversation.model_validate` (`routers/folders.py:157-172`). Query: `folder_id ==`, and
  `discarded == false` unless `page.IncludeDiscarded`, ordered `created_at` descending,
  `offset`, `limit`; rows with a truthy `deleted` are dropped after the page is read
  (`database/folders.py:345-357`). Python serves these rows without the by-id read's
  decryption step; the Go view must never put an unopened protected value on the wire
  (contracts D5), so the owner decides and records that as its own departure.
- The list query needs an order of `created_at` descending with the document name in the
  same direction to use the existing index (`firestore_index_registry.py:316`);
  `docstore.Tx.ScanChildren` appends the name ascending, and has no offset.

**Until it lands.** `folderstore.UnportedViews` returns `folders.ErrViewsUnported`, served as
`500` with reason `views_unported`. The move route asks for the view before it writes, so
it writes nothing while the view is missing. Corpus cases `folders-conversations-*` and
`folders-move-*` (the success ones) fail until then.

The adapter is wired at `ca5edc7eeac4`. Live replay still differs on owner-view language and structured metadata. Folder lists also differ on arrival and recording timestamp projections. The list adapter reads each scanned conversation again. Reuse the projected snapshot and version where possible while retaining deletion and attachment handling.
