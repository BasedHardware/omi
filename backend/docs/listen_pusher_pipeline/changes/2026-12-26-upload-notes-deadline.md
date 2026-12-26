# Bound the automatic notes attempt for personal-key uploads

[Segment uploads](../sync-and-recovery.md#from-segments-uploads-finish-in-the-finalization-job)
use one request budget. An interrupted response can follow a successful
provider request, so the upload reserves its attempt before processing.
After a timeout the saved transcript stays available for manual summarization.
A matching replay of an expired reservation settles without another model call.
When the supplied session ID already names a completed cloud recording with
the submitted words, return that recording. Matching words alone establish
no link. The personal-key marker applies only to its transcript revision.

Deploy the gateway with the backend. The backend sends its absolute deadline
on the internal request. The gateway limits its provider call to the remaining
time and cancels it if the caller disconnects. An older gateway ignores the
header. No migration or new flag is required.

The upload tests cover cancellation, preserved words, repeated sends, a lost
settlement and a preferred template sharing the notes request. The screen
frame tests cover an empty submission and its cached replay.
