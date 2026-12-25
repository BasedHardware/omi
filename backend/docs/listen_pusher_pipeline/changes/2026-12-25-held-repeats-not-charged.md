# Held audio a conversation already has is not charged to the month

When a month's minutes are used up, Go holds uploaded files. A later upload with minutes left, or a settled file that
used less than it reserved, releases the oldest of them. That release never checked whether a conversation already has
the audio, so a recording streamed live and sent again as a file became a second conversation and used minutes twice.

It now makes the same check as a paid release (`recorded.go`): a repeat is set aside with `already_recorded`, costs
nothing, and the minutes go to the next held file. The check reads Firestore, so the release runs after the upload has
committed, within three seconds. When it fails, the audio stays held, nothing is charged, and the next upload or
settlement tries again.
