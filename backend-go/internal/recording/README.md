# Recording projection

Only workerd folds durable facts. No deadline changes a state or a Home response.
Dev/default deployments pin `GO_RECORDING_SHADOW=false`; production enables the workerd
reader (`#31644`) first and then prod producers after verifying session migration 028,
ACTIVE seven-day `recording_facts.expires_at` TTL on `omi-uc1`, and reader health.
This image reads and erases held audio but creates no copies.
Disable prod producers first on rollback, then stop the drain. Leave purges enabled.

| Rule | Test |
| --- | --- |
| Every pair of states, deadline, replay and Home projection | `TestEveryCheckpoint` |
| Any delivery order gives the same projection | `TestDeliveryOrder`, `TestDeliveryOrderSeeded` and `FuzzDeliveryOrder` |
| A delivery needs a live tenant and an immutable fact | `TestInvalidDelivery` |
| Receipt and projection commit once and cascade with the tenant | `TestRecordingConcurrentDeliveryAndCascade` |

## Due recordings (SCA-11601)

Keep GO_RECORD_SEAL=false while observing the shadow. Enabling both settings
gives workerd's existing service account the namespace pod list permission.
The worker takes up to 16 due Go rows for five minutes. For a stopped producer
it checks the recording session lease, retained audio and owner deletion
history again in Firestore. Unknown identity, incomplete history or a stale
pod snapshot leave the obligation outstanding. A later frame reopens the
recording. Saved words outrank an `open`, so a producer reports that reopen as a
Go `words_saved`, and workerd seals any such row whose audio is open
(`TestLateAudioAfterPublishedWordsIsSealedAgain`). Purge and claims remain responsible for any erasure.

The event wake remains the fast path. A missed card gets a fresh task name
per deadline until the source claims point to committed notes. An existing chase may retry
after builder backoff expires. Explicit holds still block it. Roll back the worker
switch before removing RBAC. Python repair stays scheduled and respects
explicit Go ownership throughout rollback.

### Maintenance

Both commands print aggregate counts and default to preview. They scan at
most 20 pages of 100 candidates per invocation and require explicit enabling
of both recording switches for writes. Run a preview first. An account being
deleted is skipped and counted as `skipped_deleting`. A candidate that the
recording guard refuses (`pushdrecord.ErrRecord`: a missing profile, a
migration in progress, a privacy block or purge, an unsupported protection
level, or live audio without cloud sync) is skipped and counted as
`skipped_record`. Any other failed read or write, or incompatible metadata,
stops the run. A preview reads in a read-only transaction.

- `workerd recording-import --since 14d --max-usd 50` limits estimated spend.
  Apply with `--apply`. The shared Firestore ledger at
  `recording_maintenance/sca11601-import` reserves one dollar per started
  minute with the owner change and outbox fact. The cap is cumulative across
  restarts. The reservation is a conservative planning allowance, not a
  billing reconciliation. A preview prints its own total as `reserved_cents`.
- `workerd repair-10783` checks the matching, flushed SQL revision and
  repairs only old, single-source transcription failures. The original
  dead letter remains history. A second apply finds the completed source
  ineligible. Production runs are dry-run only. A production apply requires
  a separate Release-reviewed Job after the Chief of Staff and Go lead
  approve the dry-run counts. No flag or approval receipt enables it here.
  Local `--apply` requires `OMI_ENV_STAGE` set to `dev`, `local` or `test`,
  a non-production project, a loopback Firestore emulator and local Postgres.

Keep both commands offline until deployment owners have reviewed the preview,
the Firestore read budget and the serving readers of quiet cards.
