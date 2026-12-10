# 2026-12-10 Live admission retry deadline

Live admission logs now identify the failed stage and use bounded reasons for
`ValueError`, including exhausted Firestore transactions. Artifact upload
gets up to 30 seconds to start after receipt commit acknowledgement. The
pending deletion window still needs enough time for the upload to finish.

An ordinary capture that has not admitted gets a one-hour retry window from
enqueue. The drainer caps record backoff at the deadline and moves expired rows
to retained `dead` under the existing privacy fence. The private requeue endpoint
gives the capture a fresh window. Healthy partial inventory polls continue and
a failed partial poll starts a separate one-hour window.
