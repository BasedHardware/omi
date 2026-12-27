# Keep shared audio when one conversation is deleted

A recording stays while a living conversation claims or lists it. A delete request that names the recording's own ID
changes nothing and gets the answer for a merged source: 204 `already_deleted` in the app API, 404 in the developer API.
Once no living conversation uses it, a delete works as before. What the app shows is always deleted: conversations, and
a recording that was in progress when the request read it. An ID without a row stays only while a living conversation lists it as a source it
was merged from.

Deleting an entry that a sync already merged into another conversation leaves the merged conversation unchanged. The
entry's audio goes when that conversation is deleted.

With `X-Omi-Expected-Updated-At` the revision is compared first: a changed one gets 412, and a matching one gets the answer
above, also when the request is repeated.

The delete's own transaction decides, for the direct, accepted and developer routes. If an open merge or a failed read
leaves the answer open, the request gets a retryable 503 and nothing is stored. The row of an ordinary conversation
decides alone, without further reads. No new flag, field or index.

See the [emulator tests](../../../tests/integration/test_shared_conversation_audio.py).
