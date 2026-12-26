# Late uploads of a split recording (`late_rollover_upload`)

What it does: `docs/listen_pusher_pipeline/changes/2026-12-25-late-rollover-upload.md`.

## Hard conditions

While the switch is on for anyone, all of these must hold.

1. **`WORKER_QUIET_RECOVERY_ENABLED` is off in workerd.**
2. **`WORKER_MERGE_RETRACTION_ENABLED` is off in workerd.** Both mark conversations as deleted and leave their audio. A
   repeated upload would then erase the stored original of a recording that nobody deleted.
3. **The phone's clock is at most 1 s off** (`CLOCK_LIMIT_SECONDS`). Speech is stored under the phone's own times. Do not
   raise the limit without the numbers of the first week (`clock`, below) and a decision of the owner.
4. **Markers in `deleted_conversations` never expire.** No TTL rule on this collection: they are what keeps deleted
   speech from coming back.
5. **Nobody is admitted whose recordings were removed without markers.** A cleanup by hand, for example after a request to
   Support, may leave none. The phone can still hold those files, and nothing here can tell that they were deleted. Check
   every account against the list of such cleanups before it is added to the rule.

## What stops by itself

Conditions 1 and 2, in two ways. Each keeps every late upload at its 409: no conversation is read, nothing is erased,
and the phones keep their files.

| `omi_record_wal_handoff_late_rollover_uploads_total` | What happened | Who starts it again |
|---|---|---|
| `stopped` | A workerd started with one of the two settings. Before it could mark anything it wrote `disabled: true` to `ops_kill_switches/late_rollover_upload` (Firestore, database `omi-uc1`) | **Only a person, see below.** It stays when the setting is off again and when workerd is rolled back |
| `go_deletions` | workerd says that one of the settings is on, or does not say at all (it does not answer, or is too old to know the question) | Goes on by itself, unless `stopped` is set too |

If the stop cannot be written, workerd does not start. If the backend cannot read it, the upload is refused (`failed`).
Each backend process reads both again every minute, so an upload may still run for up to two minutes after the stop.
Right before it would erase a stored original it reads the stop once more, so nothing is erased in that time either. A
workerd from before this change writes no stop: never roll back to one with a setting on.

If workerd does not start and its log says `could not stop late uploads`, it could not write to Firestore. Its other
work stands still too, transcription included. Repair the access to Firestore, or take the setting off again.

## Where things are

- The switch `late_rollover_upload`: a rule in PostHog, project 302298, key `late_rollover_upload`. It says which accounts are in.
- workerd: Deployment `prod-omi-workerd`, namespace `prod-omi-backend`, cluster `prod-omi-gke`. Its two settings come from
  `backend-go/deploy/workerd`.
- The stop: Firestore project `based-hardware`, database `omi-uc1`, document `ops_kill_switches/late_rollover_upload`.

## To switch on one of the two settings of Go

The stop is a safety net, not the procedure:

1. Deactivate `late_rollover_upload` and wait 10 minutes: the switch is cached, and a running upload may take some time.
2. Check that no outcome of the counter rises any more.
3. Only then roll out workerd.

## To start again after a stop

Always by hand, never by a script or an agent on a timer, and only with the yes of the owner. What Go marked as deleted
in the meantime still has its audio, and a repeated upload would erase the originals that are linked to it.

1. Both settings are off, and every running copy of workerd was started without them (`kubectl get pods`, then the
   environment of each).
2. Deactivate `late_rollover_upload`.
3. For **every account the switch has ever admitted**, also those that are out now (the history of the PostHog rule), list
   `users/{uid}/deleted_conversations` with `deleted_at` at or after `disabled_at` of the stop. A stop that a person wrote
   may have no `disabled_at`: then start from the day the switch first went on. Go's marks can be told apart:
   - a merge: the marker carries `sync_merged_into`;
   - a quiet recording: the recording session has `lifecycle_phase: discarded`, and its `updated_at` equals `deleted_at`.
   What is neither is a deletion of the person.
4. Go marked a conversation that the person did not delete: take the account out of the switch until its mark is repaired.
5. In `ops_kill_switches/late_rollover_upload` set `disabled` to `false`, and add who and when (`cleared_by`,
   `cleared_at`) and the accounts left out in step 4 (`left_out`). A later stop keeps this under `before`.
6. Activate `late_rollover_upload` for the test account first and send one file twice. The second answer must be
   `repeated`, and the stored original must still be there.

## A conflict after acceptance

Check `omi_record_wal_handoff_late_rollover_uploads_total{outcome="receipt_near_deletion"}` separately.
It counts attempts. Some phone versions can retry at every sync. Stop expanding access on the first such refusal.
Also check `deleted` when an original is missing and `many_conversations` when the marker scan reaches its limit.
Both can include retries of accepted uploads. A refusal before decoding adds no refused seconds.

On the next retry, match the same owner's committed Go receipt by engine epoch and the digest of
`late-rollover-v1:{content_id}`. Check the stored originals and their conversation links again. Never log those keys.
A direct deletion still takes precedence. For an unrelated marker the phone can get the original 202 only if
the same checks now exclude overlap for every file. Waiting a day does not move the window. Keep the refusal if
the evidence is incomplete. Never clear a deletion marker or resubmit the job to clear a conflict.

## Numbers

| Outcome | Meaning |
|---|---|
| `stopped` | Stopped until a person clears it, see above. Anything over 0 needs someone to look |
| `go_deletions` | See above. Near 0: a question to Go that fails counts too. If it stays up, a setting is on or an old workerd runs |
| `deleted` | A deletion may cover a new upload, or a stored original links to a deleted conversation |
| `receipt_near_deletion` | Go already accepted the files and the originals remain stored. An unlinked deletion may overlap. The phone sees 409 and keeps its copy |
| `clock` | A clock 1 s to 2 min off keeps the upload away, and nothing else was found up to there. Its speech is `late_rollover_seconds_total{kind="clock"}` |
| `clock_far` | 2 to 10 min off |
| `clock_unknown` | Over 10 min off, or no usable send time |
| `failed`, `not_stored`, `changed` | Expected to stay near zero |

`clock` is **at most** what a limit of 2 min would let in, for uploads and for seconds:

- The last checks (stored, compared again, admitted by Go) come later and can still refuse.
- The times are compared as the phone gave them. With a clock 60 s off, up to 60 s look missing though the server has
  them, and a higher limit would send them **twice**.
- A file counts again each time the phone sends it. The retry interval depends on the client.

To stop everything: deactivate `late_rollover_upload`. The 409 comes back, and nothing accepted before is touched.
