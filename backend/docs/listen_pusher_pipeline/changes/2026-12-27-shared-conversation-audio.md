# Keep shared audio when one conversation is deleted

A finished recording stays while a living conversation claims or lists it. A delete request that names the recording's
own ID records no deletion and gets the answer for a merged source: 204 `already_deleted` in the app API, 404 in the
developer API. Once no living conversation uses it, a delete works as before. What the app shows is not checked: a
conversation, or a recording that was in progress when the request read it, is deleted as before. An ID without a row
stays only while a living conversation lists it as a source it was merged from.

Deleting an entry that a sync already merged into another conversation leaves the merged conversation unchanged. The
entry's audio goes when that conversation is deleted.

With `X-Omi-Expected-Updated-At` the revision is compared first: a changed one gets 412, and a matching one gets the
answer above for as long as the recording is in use.

The delete's own transaction decides, for the direct, accepted and developer routes. If an open merge or a failed read
leaves the answer open, the request gets a retryable 503 and no deletion is recorded. The row of an ordinary conversation
decides alone, without further reads.

The delete record of a recording that nothing used gets `recording_unused: true`, and only then does its delayed erasure
ask again. A delete accepted before this change, or of a recording in progress, finishes as it did, and so does every
delayed erasure that an earlier release runs. No new flag or index.

See the [emulator tests](../../../tests/integration/test_shared_conversation_audio.py).
