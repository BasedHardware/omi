# Go session cleanup reads legal holds and waits for leased work (SCA-7612)

What workerd's session cleanup now guarantees:

- **Legal hold.** Each cleanup reads `legal_holds/{uid}` right before it erases. An active hold, or one that
  cannot be read, keeps the data. After a release the cleanup finishes by itself.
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
2. Run the workerd migration job before installing the new workerd. `008_purge_wait.sql` only adds nullable
   columns, and the old binary ignores them.
3. Do not roll workerd back past this version while legal holds are active.
4. The Python part can deploy before or after workerd.

## Evidence

The contracts and the tests that hold them are listed in `backend-go/internal/adapters/sessionprivacy/README.md`.
Test results are on the pull request. Nothing here has been measured in production yet.
