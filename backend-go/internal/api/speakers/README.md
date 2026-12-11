# Speakers Slice 1

The unit declares six routes for Captain to mount. The adapter supplies owner-scoped metadata and speech-profile status.

| Contract | Test |
| --- | --- |
| Six reviewed policies and deletion gates | `TestReviewedRoutePolicies` |
| Shown input defaults, event timing, and disabled pacing | `TestShownEventAfterStore`, `TestRequestValidation` |
| Dependency and person lookup errors | `TestMetadataAndProfileErrors` |
| Draft replay inputs match the six route declarations | `TestSlice1DraftFixtures` |
