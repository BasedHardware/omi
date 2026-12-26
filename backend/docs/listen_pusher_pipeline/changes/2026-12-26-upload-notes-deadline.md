# Bound the automatic notes attempt for personal-key uploads

[Segment uploads](../sync-and-recovery.md#from-segments-uploads-finish-in-the-finalization-job)
use one request budget. An interrupted response can follow a successful
provider request, so the upload reserves its attempt before processing.
After a timeout the saved transcript stays available for manual summarization.
A matching replay of an expired reservation settles without another model call.
No migration or new flag is required.

The upload tests cover cancellation, preserved words, repeated sends, a lost
settlement and a preferred template sharing the notes request. The screen
frame tests cover an empty submission and its cached replay.
