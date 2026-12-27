# Keep shared audio when one conversation is deleted

A recording stays while a living conversation claims or lists it. A delete request that names the recording's own ID
changes nothing and gets the answer for a merged source: 204 `already_deleted` in the app API, 404 in the developer API.
Deleting the conversations that use it releases it as before. What the app shows is always deleted: conversations, and
a recording while it is in progress.

The delete's own transaction decides, for the direct, accepted and developer routes. If an open merge or a failed read
leaves the answer open, the request gets a retryable 503 and nothing is stored. The row of an ordinary conversation
decides alone, without further reads. No new flag, field or index.

See the [emulator tests](../../../tests/integration/test_shared_conversation_audio.py).
