# Screen frame storage

| Rule | Test |
| --- | --- |
| Enqueue retries deduplicate. Request ownership and generation gate metadata, and concurrent promotion yields one attached photo. | `TestFrameRequestThroughPhotoRead` |
| Screen activity replaces duplicate rows, respects the UTC day boundary and refuses writes for a deleting account. | `TestSyncRoundTripAndDeletionFence` |
| Public screenshot signing requires the owner setting and shareable conversation. Deletion removes its frame document. | `TestScreenshotSettingsAndSharedAudienceGateSigning` |
| Owner activity lists preserve extra desktop fields. | `TestActivityListPreservesDesktopFields` |
| Hash the supplied target before normalizing persisted metadata. | `TestDedupeUsesOriginalTargetBeforeNormalization` |
| A conversation with a deletion marker, under its document id or its stored id, has no frames, photos or shared screenshots, and takes no changes. | `TestDeletedConversationHasNoFrames`, `TestDeletedConversationHasNoPhotoAndNoSharedFrames` |
| A marker that cannot be read gives an error, not an answer. | `TestUnreadMarkerIsNotAnAnswer` |
