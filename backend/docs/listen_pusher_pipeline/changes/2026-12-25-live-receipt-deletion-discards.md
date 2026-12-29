# Live receipt pages exclude confirmed deletion discards

The [receipt alert](../../runbooks/audio-durable-outbox.md#live-session-ended-with-unreceipted-audio)
counts a socket once if any window still needs a receipt at settlement. The decision belongs to
each window. A receipt or a deletion for one window cannot clear a failure on another.

- Pusher deliberately releases buffered and retained audio once projection confirms the owner is
  gone (deleted or absent from the authoritative store). A missing media object alone does not
  establish that. An earlier admission failure still counts.
- Python storage raises `CaptureDeleted` on a deletion marker. A raw-live reservation can also
  refuse a tombstoned conversation before choosing a bucket. Both are distinct from an
  account-wide `DestructiveOperationInProgress`, which can block unrelated recordings.
  Listen with holds enabled already releases confirmed user deletions and retries refusals.
  With holds disabled, the final flush now skips confirmed deletions when selecting a failure.
- pushd drops a conversation on `ErrConversationDeleted`. Keep paging on owner fences and
  `ErrDeleted` during upload. The latter combines tombstones and competing operations in
  `pushdowner.Store.CheckCommitted`, so the writer result alone cannot prove deletion.

The counter keeps four reasons and three bucket modes. This changes telemetry only.
No flag, storage, privacy, ACK, replay or routing change.

## Listen rollout evidence

Release reported roughly 340–600 Listen `other` sessions per half hour from Dec 24 23:00
through Dec 25 01:59 UTC and zero from 02:00 through the 04:18 sample (SCA-10567).
SCA-10543 recorded 15,644.8 seconds discarded as `storage_refused` on 39 hold-off pods
in the hour ending 01:23:41 and zero on four hold-on canaries. The fleet rolled from
`9ef7ce8` to `a8ee6a2` at 01:15–01:36 with the explicit hold binding. The first full
hour enabled had zero storage-refused seconds. The receipt classifier was unchanged
between those revisions.

An interrupted flush can leave a window without a classified exception or an active pack
waiting for capacity. Both can report `other`. Aggregate seconds cannot identify the
affected sockets or establish a counting bug. The three later stored but unlinked packs
are tracked separately in SCA-10543. Keep unexplained increases actionable.

## Verification

[Python sessions and alert](../../../tests/unit/test_live_audio_unreceipted.py),
[Pusher admission](../../../tests/unit/test_pusher_storage_pcm_saturation.py) and
[pushd sessions](../../../../backend-go/cmd/pushd/custody_metrics_test.go) cover the boundary.
