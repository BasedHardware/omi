# Screen frame storage

| Rule | Test |
| --- | --- |
| Enqueue retries deduplicate. Request ownership and generation gate metadata, and concurrent promotion yields one attached photo. | `TestFrameRequestThroughPhotoRead` |
| Screen activity replaces duplicate rows, respects the UTC day boundary and refuses writes for a deleting account. | `TestSyncRoundTripAndDeletionFence` |
| Public screenshot signing requires the owner setting and shareable conversation. Deletion removes its frame document. | `TestScreenshotSettingsAndSharedAudienceGateSigning` |
| A frame a Python merge marked `not_shown` is never served or ranked. Deleting all frames deletes it. | `TestScreenshotSettingsAndSharedAudienceGateSigning` |
| Owner activity lists preserve extra desktop fields. | `TestActivityListPreservesDesktopFields` |
| Hash the supplied target before normalizing persisted metadata. | `TestDedupeUsesOriginalTargetBeforeNormalization` |

Before mounting this adapter, account for merged notes with more than 200 documents. Hidden pictures count
toward `frameBound`, so reads and deletes can return a conflict even when only seven pictures are visible.
