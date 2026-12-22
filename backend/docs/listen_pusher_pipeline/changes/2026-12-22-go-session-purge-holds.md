# Go session cleanup reads legal holds and waits for leased work (SCA-7612)

What workerd's session cleanup now guarantees:

- **Legal hold.** Each cleanup reads `legal_holds/{uid}` right before it erases. An active hold, or one that
  cannot be read, keeps the data. After a release the cleanup finishes by itself. The same transaction takes
  `go_session_erase_gates/{uid}`, so a new hold is refused until the erase has committed; the operator tries again
  in a minute. Only hold placement reads this gate, so it blocks no user's writes. It covers about five seconds of
  work, each slice reads the hold again, and a leftover gate expires after 20 seconds.
- **Order.** An account purge starts once leased work can no longer write a result, at most 15 minutes later. An
  owner with no leased work starts at once. The Python account wipe also sweeps the owner's Go staging prefix,
  and sweeps it again about ten minutes later.
- **Refusal.** Unpublished transcript text leaves the publishable data at once, and the next pass erases it
  after the same hold check. Source audio of transcribed and silent chunks is erased too.
- **Inferred purge.** It erases only when the conversation is confirmed deleted or the owner's queue is already
  erased. An account deletion that can still be cancelled makes it wait.
- **Waiting rows.** A row that waits or fails is backed off with its reason, and the rows after it carry on.

`omi_session_privacy_waiting_rows` and `omi_session_privacy_waiting_age_seconds` report unfinished cleanup by kind
and reason. The older age gauges leave out correct waits, so the 24-hour alert means a cleanup is late.

## Rollout

1. #29738 merges first.
2. Deploy the support API, then workerd. Until the new workerd serves, cleanup behaves as it does today.
3. Run the workerd migration job before installing the new workerd. `008_purge_wait.sql` only adds nullable
   columns, and the old binary ignores them.
4. Protection starts once the last older workerd pod is gone. Check that every running pod reports the new image
   digest: `kubectl -n "$namespace" get pods -l app.kubernetes.io/name=workerd -o custom-columns=POD:.metadata.name,IMAGE:.status.containerStatuses[*].imageID`.
5. The other Python services can deploy before or after workerd.

## Rollback

Fix forward. Roll workerd back past this version only if no legal hold is active and no withheld text is waiting.
Check both right before the rollback:

- `SELECT count(*) FROM session_owner_privacy WHERE withheld_text IS NOT NULL;` returns 0.
- `sum(omi_session_privacy_waiting_rows{kind="text"})` is 0.

## Evidence

The contracts and the tests that hold them are listed in `backend-go/internal/adapters/sessionprivacy/README.md`.
Test results are on the pull request. Nothing here has been measured in production yet.
