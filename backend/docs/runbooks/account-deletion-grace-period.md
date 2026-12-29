# Account deletion grace period

`DELETE /v1/users/delete-account?grace=true` keeps the account's existing Firebase UID and
starts the configured grace period when the client explicitly opts in. Requests
without `grace=true` keep the existing immediate-erasure behavior, including
requests from released clients that do not have restore UI. It cancels billing,
revokes Firebase refresh tokens, and removes owner API/OAuth credentials when
the request is accepted. The `account_deletions/{uid}` marker immediately fences ordinary API,
capture, and processing access. Authentication remains enabled so the owner can
sign in to the same UID; blocked requests return
`account_pending_deletion`. The status, restore, and `erase_now` routes use a
restricted auth dependency and do not run normal account registration or
content recovery.

## Owner API

- `GET /v1/users/deletion-status` returns the current deletion status,
  `pending_deletion`, `wipe_at`, the enabled `grace_period_days` policy for a
  new deletion, and metadata-only loss counts for held audio and deferred
  processing backlog. A disabled kill switch reports zero grace days.
- `DELETE /v1/users/delete-account` accepts `{"erase_now": true}` to bypass
  the grace period, including when promoting an existing pending request.
  Grace requires the explicit `?grace=true` query parameter and a positive
  configured window; omitting it erases immediately.
- `POST /v1/users/restore-account` cancels a still-future grace marker. Restore
  changes the marker to `cancelled`, lifting the access and capture fences. The
  subscription remains cancelled, and deleted API/OAuth credentials must be
  recreated. If the deadline has passed or a wipe has been claimed, restore
  returns `409 account_deletion_not_restorable`.

The Firebase Auth user is intentionally not disabled. This keeps sign-in
available for the same UID; the durable marker supplies the pending-deletion
state and blocks every ordinary route until restore or wipe. Refresh tokens are
revoked at admission, so a client may need to sign in again before restoring.

## Configuration and execution

- `ACCOUNT_DELETION_GRACE_ENABLED` defaults to `true`. Explicit `false` is the
  global kill switch and returns even opted-in deletion requests to the
  existing immediate-wipe path.
- `ACCOUNT_DELETION_GRACE_WINDOW_DAYS` defaults to `14`; values are clamped to
  `0..365` whole days.
- `ACCOUNT_DELETION_DISPATCH_MODE=cloud_tasks` remains the production wipe
  executor. The reconciler selects `pending_deletion` markers only when
  `wipe_due_at` has passed and immediate billing/session actions are recorded
  as complete. The Cloud Tasks claim checks the same deadline transactionally.
  A restore and a due-time claim therefore have one Firestore transaction
  winner.
- The worker still acquires the existing destructive-operation gate and
  rechecks legal-hold authority before provider cleanup, owner-prefix sweeps,
  vector removal, or recursive Firestore deletion. Those gates are unchanged.
- A confirmed active legal hold ends the dispatch with HTTP 200
  `blocked_legal_hold` and one `Account Deletion Wipe Blocked` event.
  For rollback, the marker keeps `wipe_status=failed`. A current legal block
  has `wipe_blocked_class=LegalHoldActive`, `wipe_blocked_operation=legal_hold_authority`,
  and matching `wipe_blocked_at` and `wipe_failed_at`. A later failure updates
  `wipe_failed_at` and supersedes that block. The reconciler checks the hold
  and requeues the same job after release. No marker edit is needed.
  Unreadable authority prevents erasure and is retried.
- Owner-prefix sweeps go page by page, 500 names at a time. Before each page, and
  once a minute inside a slow one, the worker renews its run lock and heartbeat and
  checks the gate and legal holds again. A refusal ends the attempt: the one delete
  each worker is running finishes, and no other starts, not even for the next
  version of the same file. The next attempt continues with the files that are
  left. A sweep counts as finished only when a new listing is empty.
- The Omi flag `account_purge_parallel` spreads a page over 16 workers shared by
  all wipes in a process. Without an active rule, or when the flag store cannot be
  read, files go one at a time. A running wipe follows a change from its next page.

## What a restore restarts

The pending deletion ends the owner's transcription units that a worker, a retry or an allowance check touches
(`privacy_blocked`, `privacy_blocked_reason=account_deleted`) and closes the wake row of units that wait for a
vendor. `utils/batch_pipeline/deletion_restart.py` restarts them after a restore. A recovery unit that waited for
its original's text (`database/record_recovery_gate.py`) names no reason and is not among them.

- The restore writes `stopped_units_restart.{prod,dev}.due_at` on the marker in its own transaction and starts the
  first pass. The reconciler finishes it and removes its stage's entry after a full pass that began two minutes or
  more after the restore. A pass is bounded to 45 seconds and saves its place in the entry. An account that used up a
  pass is due again behind the others, and one whose pass failed is due 15 minutes later.
- A closed wake row does not say which privacy check closed it, and it is removed after 14 days. So the restart takes
  every vendor unit of the account whose wake row is gone or was closed for privacy, also when something else closed it.
  All checks below hold for it as they are now.
- Each unit is read again and written in its own transaction behind the ordinary privacy fence, so its generation,
  its conversation and the account's state are checked at that moment. Fields other than its state, clocks, service
  class and allowance decision stay. Its words land at the time it was recorded.
- A unit stays closed when its conversation or part of its time was deleted by hand, or when a deletion marker
  cannot rule that out (`backlog_release_checks.deleted`), when its sound has a result, is in another recording or
  in another unit of the same source and device, when nothing says at what time it was recorded (`undated`), or when
  its stored input is gone. A refusal by the fence replaces the reason on the row.
- A row from before `capture_clock_reset` proves its time by its anchor, which intake named after the time in the
  file. If it cannot, it is `undated` too, as is every unit of such an upload that named its conversation. So is every
  such row queued before 1 December 2026: until then a time that the phone had only guessed was not marked. The pieces
  of a native recording need no such proof. Another unit without that field counts at its stored time, so a second copy
  of the same sound from a recorder with a reset clock is not recognised there.
- An undated vendor unit goes on only while its call is awaited (`ABANDON_SECONDS`, 15 minutes): the call brings its
  words with or without this pass. Later the stage would send the sound again, so the unit ends as `undated`.
- While the account is with the Go engine, a unit that only the Python engine merges waits (`other_engine`): back in
  the merge, it would hold up the recordings that still commit there. The list is walked again every hour, without an
  end.
- An active legal hold stops the pass; it looks again every hour. A later deletion removes the entry, and its own
  restore writes a new one. While some units cannot be judged, the list is walked every 15 minutes, 96 times (`walks`
  in the entry). Then the pass logs `event=deletion_restart outcome=gave_up` and removes the entry. A pass that a hold,
  an error or its time limit ended is not counted, nor is a walk while a unit waits for the other engine, so such an
  entry stays until its cause is gone. Setting `stopped_units_restart.<stage>.due_at` on
  the marker to the current time starts a new walk.

Each pass logs `event=deletion_restart outcome=pass` with counts per outcome.

## Audio custody audit

The account wipe is the only account-wide owner-prefix erasure and now runs only
after the grace deadline. Its private-cloud prefix sweep includes
`chunks/{uid}/`, including `chunks/{uid}/cap-held/`; the separate recordings
bucket and batch-pipeline owner prefixes are removed by the same final wipe.
Held-audio manifests have no application TTL. Batch artifact retention is armed
only after successful projection completion; unfinished or failed held work has
no cleanup deadline. Completed batch artifacts may still follow their existing
completion-based retention while an account is active. User-initiated
conversation deletion and recording-permission deletion keep their existing
immediate semantics.

## Owner sign-off

The privacy policy and account-deletion confirmation copy must receive product
and privacy-owner sign-off before the user-facing rollout. The current app UI is
not changed in this backend change; it should explain the deadline, restore
option, billing cancellation, and the held/backlog counts returned by status.
