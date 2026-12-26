# Batch admission percentage survives deploys

The admission source of truth is the existing Firestore control document
`rollout_cohorts/_ramp`, field `envs.prod.percents.batch-pipeline` (or the
corresponding environment). `database/rollout_cohorts.py` validates it and
revision-checks writes with atomic history. `utils/rollout/runtime_percent.py`
caches it for 30 seconds, bounds reads to one second without SDK retries, and
keeps the last good value on errors. Cold reads with no usable document use
`BATCH_PIPELINE_PERCENT`, defaulting to zero. Explicit policy replay flags stay
hermetic. The existing `BATCH_PIPELINE_ENABLED` master switch still applies.

`utils/rollout_cohorts.py` warms the percentage and membership caches before
admission, including HTTP worker preloads and async listen/sync warmups. Async
warmup shares a 1.25-second budget and never blocks the event loop. An unavailable
read can still use the documented fallback after failure is confirmed. While a
cold read is pending, the effective percentage stays at zero; a stale env
fallback cannot admit traffic before the remote value arrives.

Deploy manifests and listen charts omit `BATCH_PIPELINE_PERCENT`. Cloud Run's
merge update preserves any old env value solely as a fallback. A fresh install
uses the code's zero default. Neither a deploy nor its post-deploy env restore
is a ramp operation. Do not add this key back to rendered deployment config.

Allowlist membership is already independent runtime config:
`rollout_cohorts/{uid}.cohorts.prod.batch-pipeline`, read through the bounded
60-second membership cache. Use `backend/scripts/rollout_cohort.py` and the
[cohort migration runbook](rollout-cohorts.md); do not move or union memberships
as part of seeding a percentage. Explicit stored denials beat retained env
fallbacks. A percentage rollback does not revoke separately granted members.
The cohort migration verifier validates `_ramp`, `stt-cap-dispatch`, and
`held-content` control documents separately and retains its full member-inventory
bound after seeding.

## One-time migration (rollout lead)

The code change does not write production or enable a ramp. The brief's intended
seed is **0%**. Verify the current effective percentage on every traffic-serving
artifact and read the existing document before applying that seed; historical
ladder comments are not live evidence. Preserve unrelated percents, environments,
membership and locks. In particular, do not lower `first-summary` from its
existing quality floor. No new credential or collection setup is required.

Use the existing `backend/scripts/rollout/ramp_set.py`. With the appropriate
read-only GCP tier, inspect `--env prod --show`. For the lead's authorized write,
select `prod-operator`, then dry-run:

```bash
backend/.venv/bin/python backend/scripts/rollout/ramp_set.py \
  --env prod --percent batch-pipeline=0 --expected-revision <observed-revision> \
  --actor lead --reason seed
```

Review the plan, then add `--apply` to perform the CAS write. If a populated
entry already exists, follow the tool's operator-lock protocol first; never
clear someone else's lock or retry a stale revision blindly. Read back with
`--show`. This lane performs no seed or other production write.

## Controller, train and guard cutover

There are two controllers: public `backend/scripts/rollout/ramp_controller.py`
already writes this document; the workspace `infra/rollout/bin/ramp_controller.py`
prepares external operator packets which still edit Cloud Run env. Retain the
approved controller's authority, attribution, hold and epoch checks while moving
its final write to `write_ramp`: expected revision, actor, reason, and gate verdict
must be recorded together with history. Use the existing public writer instead
of raw Firestore updates. All rollback writers must use the same document too.

Before any positive remote ramp, the lead must migrate and qualify these
workspace-owned tools together (outside this public PR):

| Tool | Required change |
| --- | --- |
| `infra/rollout/bin/ramp_apply.py`, ladder operator packets | Replace percent env/traffic edits with a guarded remote CAS write. Keep unrelated service settings under their existing owners. |
| `infra/rollout/ops_env.py`, `bin/train.sh` | Stop saving/restoring the percentage as ramp intent. A train never writes `_ramp`. |
| `serving_revision.py`, controller/observer, `paired_gate.py`, ladder C | Compare effective runtime percent and config revision; env entries alone cannot prove apply or rollback. Preserve serving-artifact and epoch checks. |
| External rollback/paired packets | Change the remote percentage, retain paired mobile ordering and verify the runtime readback. |

The public in-cluster guard (`charts/incluster-guards/files/batch_guard.py`)
also rolls back **env only**, and its snapshot requires an env entry. Its
checked-in release is disabled pending separate qualification. It cannot be
activated or relied on after this cutover without a reviewed remote rollback
path and the separately approved access it needs. Verify its installed state;
do not infer it from Git. Preserve an effective safety owner throughout migration.

After each config write, wait at least the cache TTL plus the bounded read,
then verify effective percentage/config revision in the serving processes.
`omi_runtime_percent{name="batch-pipeline"}` reports the cached remote value;
`omi_runtime_percent_source` and `omi_runtime_percent_read_error_seconds` identify
fallback/LKG and read outages. A document read alone proves intent, not runtime
acceptance. Check every receiving artifact's release identity and a new admission
metric or log; repeat after a deploy and require the effective percentage to stay
unchanged. A stale or unknown runtime readback holds expansion.

## Rollback

Revert the PR to restore manifest defaults and the previous warmup behavior;
the existing env fallback still works when no remote percentage is usable.
Keep a verified private fallback snapshot through migration. Remote config
already wins in the previous backend too, so an env-only rollback **cannot**
override a seeded document. To stop new percentage admission, the authorized
operator must CAS-write the remote value to zero and verify it after the TTL
(or use the existing master kill switch). Restore verified fallback env when
rolling back to an artifact that lacks the remote reader. Already admitted
obligations drain under their persisted policies.

Purges of Go recordings in v3 wait until `workerd` serves
`/conversation-close`, and wait again after a `workerd`-only rollback: the
call returns 404, the purge reports `go_waiting` and retries every 5 minutes.
Nothing is lost, but deleted audio is kept in the meantime, and no alert
watches `go_waiting`.

## Playable audio for Go uploads

`workerd` asks Python to save the playable audio of each recording once its text
is published. At most one save per recording is out at a time. How deleted audio
stays deleted: [change note](../listen_pusher_pipeline/changes/2026-12-23-go-session-audio-purge.md).

Deploy in this order:

1. Apply `workerd` SQL migration 022. The new `workerd` reads its columns, so it
   must not start first. An older `workerd` ignores them.
2. Roll `backend-sync`, then `backend`, `backend-listen`, `backend-integration`
   and `backend-sync-backfill` to 100%. `backend-sync` runs the save and erasure
   tasks; any of the first three can hold the purge lease and dispatch erasures.
   v3 purges of Go recordings wait from here until step 3.
3. Install `workerd`. Saving is on by default.
4. In the first hour read `omi_go_session_audio_sessions_total` (saves),
   `omi_go_session_audio_listings_total` (bucket listings) and
   `omi_go_session_audio_chunks_total{outcome="stored"}` (objects written).
   `omi_go_session_audio_purge_passes_total{result="clear"}` rises about once a minute.
5. Provision the `omi-go-session-audio-*` alerts. Recordings published before
   this need a [backfill](../../../backend-go/deploy/workerd/README.md).

`omi_go_session_audio_sessions_total{outcome=~"row_sync_off_.*"}` counts saves refused because the conversation's
row has cloud sync off. Those recordings have no player, and their staged copies expire. Before it refuses, a save
corrects an off that only an old summary's default can have written, and saves as usual (`corrected_rows` in its log
line). The label says why an off stayed:

| Label | The off stays because |
| --- | --- |
| `joined`, `merged` | Go did not create the row: it was a live recording, or the session was merged into another row |
| `merged_sources`, `other_writer` | Another recording was merged into the row, or an assignment wrote to it |
| `other_speech`, `unattributed`, `no_words` | A line is not from this session's pieces, carries no piece, or there is none |
| `unproven` | Some lines are from pieces that were settled earlier, and `workerd` is too old to confirm they are this session's. Install the new one; the next save looks again |
| `disabled` | `GO_SESSION_AUDIO_CORRECT_SYNC_OFF_ENABLED` is false. That stops new corrections and undoes none |

`unlisted_card` counts saves whose target is a manually merged v3 card. It lists no audio saved under itself, so
nothing is stored there.

### Pull playback saves on spare Batch CPU

`go-playback-saver` claims owed sessions from `workerd` and saves them on idle CPU of the Batch nodes. Excess Pending
pods are expected and carry no GPU request.

**It limits its own spending** (`utils/batch_pipeline/audio_saver_budget.py`): $30 a day through January 11, 2027 UTC,
then $20, all-in at list prices. David set both on 2026-12-24, so changing them needs his yes. Every Cloud Storage
request is counted as it is sent, with its bytes. Each save adds a fixed price for Firestore, and each hand-back one for
Cloud Run. A pod spends at a steady rate and waits when it is ahead, so a day can't pass the limit, whatever restarts.
The pods share the limit by `audioSaver.replicas`: change the chart value, never scale the Deployment by hand.
`sum(increase(omi_go_audio_saver_spent_usd_total[1d]))` is the estimate; compare it with billing after the first day.

Three of four claimed sessions are ones owed for less than a day. The rest are the longest owed, so paused days are
caught up while new recordings go first. At the limit, saves wait and stay owed.

**Access of its service account, and nothing wider:**

| Access | Scope |
| --- | --- |
| Custom role: `storage.objects.get`, `.create`, `.delete` | `omi-private-cloud-sync`, only objects under `chunks/` |
| Custom role: `storage.objects.list` | the same bucket, only for a list prefix under `chunks/` |
| Custom role: `storage.objects.get` | the Batch staging bucket, only objects under `batch-pipeline/batch_pipeline_prod/session-staging/` |
| `roles/datastore.user` | only the database `omi-uc1` |
| Workload identity user | only the Kubernetes account `prod-omi-backend/go-playback-saver` |
| Key `GO_BATCH_AUDIO_SAVER_KEY` | the claim route and the three audio routes of `workerd`; refused everywhere else |
| `ENCRYPTION_SECRET` | from the Secret the Batch worker already uses, one key only |

Never add `storage.objects.update` or a second bucket. It can't create Cloud Tasks.

**Start.** Keep the Python purge dispatcher running.

1. Check the identity, the key and each condition above. The account has no key file, no project-level role but
   the database one, and no Secret Manager role. Every one of these must be refused, on made-up names or test objects,
   never a customer's audio:
   - in the audio bucket: get, create and delete outside `chunks/`; a list with no prefix or another prefix; a change to
     an object's settings
   - in staging: a get outside `session-staging/`, and any create or delete
   - a read of any database but `omi-uc1`
   - another Kubernetes account using this one
   - the new key on any other `workerd` route, and a wrong key on the four allowed ones
2. Install `workerd` with `intake.audioSaverSecret=go-playback-saver` (the install refuses any other Secret) and leave
   `intake.saveSessionAudio` at `off`. Nothing is claimed.
3. Trial: `audioSaver.enabled=true`, `replicas=1`, `stopUsd=2`, then `intake.saveSessionAudio=pull`. With `stopUsd` the
   saver is a Job with one pod. It ends once it has spent $2, or when its pod stops for any other reason, and nothing
   starts it again. Then set `pull` back to `off`. Resuming a trial needs the Chief of Staff's go: delete the Job first,
   and lower `stopUsd` by what was spent. Report the measured price per piece next to the list price.
4. Full run: clear `stopUsd`, which replaces the Job with the Deployment. Add replicas only if
   `omi_go_audio_saver_spent_usd_total` stays below the limit while sessions are owed.

**Watch.**

- `sum(rate(omi_go_audio_saver_saves_total[5m]))`, `max(omi_go_audio_saver_last_success_seconds)`, and increases in
  `omi_go_audio_saver_claim_errors_total` and `omi_go_audio_saver_save_errors_total`.
- `omi_go_session_audio_chunks_total{outcome="erased"}`, the unsaved share, node count and vendor spend, against the
  preceding comparable window.
- `omi-go-session-audio-overdue` uses `max(omi_go_batch_session_audio_oldest_owed_seconds)` above 86400 for 15 minutes in
  every mode. It measures the oldest outstanding session by its latest result (fallback last chunk). It fires while paused
  days are caught up.
- If `omi-batch-gpu-fresh-wait-rising` fires, **scale the saver to 0 and set `intake.saveSessionAudio=off`**. That alert
  measures fresh first-lease p95 over 30 minutes above 102 seconds for 15 minutes. Check
  `omi_batch_pipeline_ready_age_seconds` separately for the oldest GPU-ready wait.

**Never set `on` to get out of trouble.** It sends every save to Cloud Run, which cost about $72 a day on 2026-12-24.

A claim scans the sessions table twice, so a pod claims up to 64 sessions at a time, starts none after ten minutes, and
waits 60 to 70 seconds after a short batch or a failed request. Consider the index below if
`sum(rate(omi_go_audio_saver_claims_total[15m])) * 60` stays above 10.

**Index for the sessions that owe a save.** `session_audio_owed` lets the claims, the retry sweep and the count of owed
sessions read only sessions that owe a save. `workerd` works the same with and without it, so it can come and go at any
time without an install or a restart. Its first key is the order in which claims take sessions, marks of `mark --first`
included, so create it only once `workerd` runs a version with migration `024_audio_mark.sql`. Before that the command
fails, because the columns are missing.

No deploy creates it. Its statement is in
[`audio_owed_index.sql`](../../../backend-go/internal/adapters/sessionstore/audio_owed_index.sql) and not in `migrations/`:
migrations run in one transaction, where `CONCURRENTLY` is refused and a plain `CREATE INDEX` blocks every write until it
is done. A pending migration that is not additive also stops every `workerd` install. Creating it in production needs its
own yes from the owner of the ledger and is recorded with its time. Merging the file is not that yes.

It costs a little on every save: a change of `audio_retry_at`, `audio_mark_at` or `audio_mark_tries` then writes to every
index of the row, which most such changes skip without it. On made-up rows (400,000 sessions) the three changes of one save
wrote 1.3 to 2.3 times as much write-ahead log (1,450 bytes instead of 630 long after a checkpoint) and left three dead
rows instead of about one. A marked session has a fourth change: 1.7 to 2.5 times as much, and four dead rows. A claim of 64
read about 1,850 pages in a large backlog instead of 27,500.

Create it while the ledger's CPU is below 65%, with the login that owns the tables (the migrator's), from a checkout of
`main`. Don't run a `workerd` install or migration meanwhile. One that changes `sessions` holds up reads and writes for up
to 5 seconds and then fails, or the build ends with `deadlock detected` and leaves an invalid index.

```sh
export PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0 -c max_parallel_maintenance_workers=0'
psql "$MIGRATOR_DATABASE_URL" -X -v ON_ERROR_STOP=1 \
  -f backend-go/internal/adapters/sessionstore/audio_owed_index.sql
```

It reads the table twice and doesn't block reads or writes. It waits for every transaction that was open before it, so
one old transaction can hold it up. Progress, in a second session:

```sql
SELECT phase, blocks_done, blocks_total, lockers_done, lockers_total, current_locker_pid
FROM pg_stat_progress_create_index;
```

Then check that it is valid, and a few minutes later that it is used. `idx_scan` must grow, and `seq_scan` must grow more
slowly than before: a very large number of owed sessions is still counted by reading the table.

```sql
SELECT indisvalid, indisready, pg_size_pretty(pg_relation_size(indexrelid)) FROM pg_index
WHERE indexrelid = 'session_audio_owed'::regclass;
SELECT idx_scan, idx_tup_read FROM pg_stat_user_indexes WHERE indexrelname = 'session_audio_owed';
SELECT seq_scan, seq_tup_read FROM pg_stat_user_tables WHERE relname = 'sessions';
```

To stop a build, press Ctrl-C. If only the connection is lost, the build goes on in the server: look at the progress before
you drop anything. A build that broke off leaves an index with `indisvalid = f`. No query uses it, but writes
may still maintain it, and creating it again fails because the name is taken. Drop it, then create it again. The way back
from a finished index is the same command. It doesn't block reads or writes either:

```sh
export PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0'
psql "$MIGRATOR_DATABASE_URL" -X -v ON_ERROR_STOP=1 -c 'DROP INDEX CONCURRENTLY IF EXISTS session_audio_owed'
```

The saver stores every piece, but lists only recordings Go created and nothing was merged into. It hands any other, about
half of all pieces on 2026-12-24, back to `workerd`, which sends its Cloud Task
(`omi_go_session_audio_sessions_total{outcome="handed_back"}`). Cloud Run then only lists them. It never leaves a list to
`record_projection_rebuild_jobs`, which nothing drained in production on 2026-12-24. The v3 sweep, every five minutes,
picks up the recordings the saver listed once they have waited ten, so expect their player 10 to 15 minutes after the
save.

Before any Python rollback, scale the saver to zero and confirm its pods have exited, then set `off`. Abandoned leases
expire after 15 minutes. Changing `workerd` alone does not recall leases or already queued tasks.

### Saving older recordings

[`mark_go_session_audio.py`](../../scripts/mark_go_session_audio.py) marks recordings that were published before
saving existed as owing a save. `workerd` then saves them like new ones. The script's header explains its commands,
its private files and every reason it ends by itself. Merging it runs nothing.

**Owner's approval.** The first `list` and the first `mark --apply` in production each need a separate, recorded yes from
the owner of the ledger and from the owner of the release. `list` only reads, but it reads the whole ledger. The review
and the merge of the script are not that yes, and neither is a yes to the other step. Every later `mark --apply` writes
to the production ledger and needs the ledger owner's approval again.

Before it:

- Saving is on, and the recordings that already wait for it are nearly done: the script marks nothing while more
  than 500 others owe a save (`others_open`). Raise `--others` only if the rest is known to be stuck.
- `omi-go-session-audio-purge-overdue` is live and quiet. Keep it on.
- Tell the on-call that `omi-go-session-audio-overdue` will fire, because every older recording was published over a
  day ago, and silence that one alert for the run.
- Nobody runs `backfill_go_session_audio.py` meanwhile.

What you need, in a folder that only you can read:

- **The `--leave-out` file**: one account id, or its SHA-256, a line, for everybody whose audio may not be kept. It is
  the union of four sources: the list of deletion requests that whoever answers privacy requests keeps, the marks of
  Support in `deletion_requests`, the accounts that were erased, and the active `legal_holds` in Firestore. The script
  reads the marks and the holds itself too. The operator builds it anew before every list. Ask for the number of
  requests that are not matched to an account, and give it to whoever approves the list.
- **Its checksum**: `shasum -a 256 FILE` prints it. A rebuilt file has a new one: use that in the next `mark` and
  `undo`. `--leave-out-recordings` works the same way.
- **The copies bucket**: `based-hardware-go-staging-audio-hold`.
- **One journal** for all runs. `in_journal` in the dry run and in the first line of `--apply` is the number of
  recordings in it. After the first run 0 means that its name is mistyped.

Then, each step only if the one before is clean:

1. `list`, then `mark` without `--apply`. `list` asks the ledger one question at a time, waits while its CPU is at
   65% or above and ends at 75% or after an hour of waiting; run it again with the same `--output` to go on. It
   writes no list while an owner could not be read (`owners_unread`). If the same owner is always too slow, only naming
   them in `--leave-out` lets the list end: owners named there are not asked about (`owners_left_out`). Read the
   `left_out_*` counts.
   `copy_elsewhere` are recordings with a file that is gone from staging while the copies bucket still has it. A save
   would settle that file as `staged_missing`, which is final, so they wait until a save can read that bucket.
   `erasure` are recordings with a file that is due for erasure or erased. Usually storage was off once. A result
   that was delivered twice could also make an older `workerd` erase a file, so this alone does not prove what the
   owner wanted. `names_unmatched` are names in `--leave-out` that fit nobody with a recording: a few may be right,
   all of them means a wrong file.
2. `mark --apply --limit 10`, then `check`. `--apply` needs `--limit`, and the dry run counts with the same one. It takes
   the top of the list, so give `--input` a file with ten lines of the list that you chose and `{"recordings": 10}` as its
   last line. Compare count, size, checksum and length of the stored files with the ledger.
   Play only a recording of our own test account. Repeat `check` 24 hours later: `files_after_delete` must be 0.
3. `--limit 100`, then `--limit 1000`, then the number that the dry run without a limit prints as `to_mark`. `--limit`
   counts the recordings of one run, so the next run goes on with the rest of the list.

**Nothing beside `mark --apply`.** The ledger answers one question of this script at a time. `list`, `check` or a second
`mark` would take turns with the run, and it ends as `blind` after 10 minutes without an answer. Create the stop file
and wait for the last line first. Only `undo` waits for nobody.

**The next list.** A long run outlives its list: the script refuses one that is older than a day, counted from the start
of `list`, and ends as `list_old`. Tens of thousands of recordings take about 20 hours by a model, not by a measurement.
So plan for a second list from the start:

1. Create the stop file, or wait for `list_old`, and wait until the run has ended.
2. Rebuild the `--leave-out` file.
3. Run `list` with a new `--output`. What is marked or saved already is not in it.
4. Remove the stop file, look at the dry run, and run `mark` with the new list and the same journal.

Delete the old list. Lists of an older version of the script are refused, because they do not end with the number of
their recordings: delete those too.

**How long.** The dry run prints `files` and `hours_at_least`, the time at `--files-per-minute` without a pause. New
recordings use the same capacity, so measure first how much they leave. The staging bucket's delete rule sets the
deadline. `mark` reads it for each step and leaves out a recording whose first file goes within 2 hours. Do not shorten
that rule before the run is done.

**New recordings.** Theirs is asked for when they are published, not through the retry list. But all saves and
summaries share the `enrichment` queue. So the script marks at most `--files-per-minute` (500), keeps at most 299
recordings open, and pauses (`state` is `paused_*`) while that queue holds more than it runs at once, while 1 in 10
summaries takes over 30 minutes, or while the ledger's CPU is at 65% or above. Over an hour for summaries ends the run.

**Stuck.** A mark that is open for half an hour moves from `open` to `stuck` and no longer holds up the rest, also after
a restart with the same journal. `workerd` goes on asking for it. More than 500 end the run. Look at them with `check`.

**Before the saver starts (`mark --first`).** With `intake.saveSessionAudio` on `off` or `pull` the older recordings can
be put in the queue ahead of time and before everything else that waits. It needs the approval of the queue's owner: it
is their queue and their daily budget. `workerd` must already run a version with migration `024_audio_mark.sql`.

1. Make the list and the `--leave-out` file as above. That file has to name everybody who may not be kept.
2. `mark --first --saver-starts TIME` without `--apply` only counts. TIME is when saving is expected to begin, with its
   zone (`2026-12-30T06:00Z`). `expiring` recordings have a file that staging deletes before two hours after that; they
   are not marked. Once the saver runs, make another list: it has them with the files they still have.
   `hours_at_least` is the time for marking, not for saving.
3. The same with `--apply --limit 10`, then `check`: `waiting` is 10. Then with the dry run's `to_mark` as the limit. A
   recording that has no published text yet is not listed; publishing it makes it owe its save by itself. One whose
   newest part is not published yet is saved up to there, and publishing the rest owes the next save.
4. The setting goes from `off` to `pull`, never to `on`, while these marks are open. **Run
   `undo --leave-out FILE --leave-out-sha256 SHA256` right before `pull`, and again after every change of that file, also
   while the saver runs.** First without `--apply`: its `names` must not be fewer than the last time. Then with `--apply`,
   and again until `undone` and `taken` are 0. This is the step that applies legal holds, deletion requests and the file
   to marks that are already set. It also takes back recordings with a file that is due for erasure or erased since
   (`erasing`): switching storage on again does not bring those back. The save checks deleted conversations and accounts,
   storage that is off and files that are due for erasure by itself.
5. If the start moves to a later time, take everything back and mark again with the new time.
   **After an outage** in which no save finished for an hour or more, do the same. Every claim counts as a try, so after
   about two hours the marks that staging deletes first have used up their 8 and wait like unmarked ones. `check` shows
   them as `returned`. Set `off` until saves work again, then `undo --apply` as in step 6, then the same `mark --first`
   command: every mark gets its place and its 8 tries back. If the list is older than a day by then, make a new one
   first. Run `undo --leave-out` as in step 4, then set `pull`.
6. To take everything back: `undo --apply`, and again until `undone` and `taken` are 0. `taken` are marks whose save may
   be running. A save that does not finish gives its mark back after 15 minutes, close to its old place: every try costs
   it under three hours of erase time. After 8 tries in a row that settle nothing it waits like an unmarked one.
   `renewed` in `check` are recordings that were published again after their mark. They owe that save like any new one,
   and `undo` leaves them.
7. If `workerd` goes back to a version without `024_audio_mark.sql` while marks are open, leave the database as it is.
   That version saves the marked recordings too, but one whose save did not finish waits behind the rest. It does not
   empty marks, so from then on `undo` can also take back a save that a recording owes by itself, because that version
   published it again. After such an `undo` make another list: it has those recordings, and `mark` makes them owe again.
   Pods of that version do the same while `workerd` rolls, so mark only when every pod is new.

How fast it goes is the saver's budget. Files saved an hour:
`sum(increase(omi_go_session_audio_chunks_total{outcome="stored"}[1h]))`. Files a dollar, which the trial already shows:
`sum(increase(omi_go_session_audio_chunks_total{outcome="stored"}[1d])) / sum(increase(omi_go_audio_saver_spent_usd_total[1d]))`.
Three of four places of a claim go to the last day, so the older ones get at least a quarter. They need at most
`4 * files / files saved an hour` hours at that share, and must be done two hours before staging deletes the last of
them. Work this out with the measured speed before marking, for each day of the list and the days before it. What
waited by itself comes after them and needs its own look. `copyKept` in `cover.go` does not limit this: it only decides
whether a piece that expired without text may be opened again.

**Leaving out more people.** Replace the `--leave-out` file in one move. The next step reads it. A recording that is
already open is still saved, so stop and `undo` first if that matters. `mark` compares the file with
`--leave-out-sha256` once, at its start. Note the checksum when you build the file, not when you start `mark`.
A file that lacks somebody it named before ends the run (`leave_out`), whatever its length: it may be cut or built by
another rule. An id and its SHA-256 are the same name.

**Leaving out single recordings.** A save settles a file that is gone from staging as `staged_missing` for good. If
another way to bring back such files still needs them listed, give `mark` its recordings with `--leave-out-recordings
FILE SHA256`, in every step and after every restart. Without such recordings say `--no-recordings-left-out`:
`mark` needs one of the two. Compare these counts in the dry run, or in the first line of `--apply`, with the number of
recordings in the file:

- `recordings_left_out`: on the list, not marked. With an `--input` of hand-picked lines 0 can be right.
- `recordings_left_out_too_late`: in the journal, so an earlier run marked them. Stop, `undo --apply` and look at them
  before you go on. What `workerd` has already taken is saved. The count is of journal lines and stays the same after
  the `undo`, so look at the recordings themselves: copy their lines from the journal into a new file and run
  `check --journal` with it. `unmarked` are taken back, `settled` are saved, and any other still owes its save.
- `recordings_left_out_unknown`: neither. `list` left them out, they have nothing to save, or the names are wrong. All
  of them means a wrong file.

The file is read once, at the start. If it changes, create the stop file and start `mark` again with the new checksum.

**Lost connection.** `unmarked` above 0 in the lines of a run: these recordings were sent to be marked but have no
mark, because the connection was lost before the ledger wrote it, or somebody ran `undo` meanwhile. The run does not
try them again. When it has ended, make another list and run it with the same journal. `mark --first` looks for them once,
when nothing is left to mark, and then ends as `unmarked`: run the same command again.

**Stopping.** Create the stop file: within a minute nothing more is marked, and up to 299 open recordings finish. `undo
--apply` takes back those whose save is not running. During a run, or right after one was killed, it can miss the
step that is just being marked. So wait for the line with `ended`, run `undo --apply`, and repeat it until it says
`"undone": 0, "taken": 0`. If that is not enough, turn saving off as below; that also
stops new recordings. Stopping halfway loses nothing by itself: a saved recording is complete, one in progress stays
owed, and the rest is unchanged, but keeps its erase date. To go on, run `check`, rebuild the list and run `mark` again
with the same journal.

**After `after_delete`:** do not go on. The save owes the erasure of such a file 1 hour and 24 hours after it was
written. Run `check` after each. The check covers the conversation and the ones it had been merged into when it was
marked, not a merge after that.

### Stopping and the accepted risk

To stop saving, install `workerd` with `intake.saveSessionAudio: "off"`
(`GO_BATCH_SAVE_SESSION_AUDIO`). No new dispatch starts, running saves finish, and
recordings stay owed with their staged copies until it is on again. Keep the new
Python services: an older dispatcher does not read `session_audio_purge_jobs`, so
its rows wait, and audio that landed after a delete waits with them.

**Do not roll `workerd` back to stop saving.** An image without
`/conversation-close` stalls every v3 audio purge of a Go recording: deleted
audio stays stored until `workerd` rolls forward again. If another fault forces
the rollback, keep it short. While it lasts, `go_waiting` rises with the stalled
purges. After the roll forward they finish by themselves within minutes.

A save ends after about 45 seconds and `workerd` asks for the next one at once, so
one long recording counts as several saves.

`omi-go-session-audio-unsaved-share` fires when more than 2% of the speech pieces
handled in 6 hours ended as `no_retained_text`, `conflict`, `row_sync_off` or `staged_missing`, at
least 100 of them, for 30 minutes. A fault that stops every piece fires within an
hour or so. One that stays just above 2% fires within 7 hours, and staged copies
last 7 days or more. A smaller share never fires: read `audio_state` for it. The
2% is provisional; set it from the first full day of saves.

The separate `omi-go-session-audio-conflict` ticket reports that a save met other audio under a piece's
name in the last 30 minutes, and clears when that window passes. The piece has no saved copy: check the
[piece counts](../../../backend-go/deploy/workerd/README.md) before staging expires, and leave the stored
object intact. An upload that starts with the stored audio adds only the rest and does not count.
`omi_go_session_audio_sessions_total{outcome="gate_busy"}` counts saves refused by a busy deletion gate.
They retry without acknowledging the save.

`omi_go_session_audio_chunks_total{outcome="erased"}` counts pieces a save erased because the owner turned cloud
sync off during their upload. If another save had just listed one, that recording does not play until its next save
rebuilds the list. A list repair is requested too, but on 2026-12-24 nothing drained
`record_projection_rebuild_jobs` in production. Expect 0. If it is ever above 0, check whether that recording plays,
and rebuild its list by hand once the owner's sync is on again.

`omi_go_session_audio_sessions_total{outcome="unlisted"}` counts saves that stored the audio but could not write the
playback list, in ten tries or because it is over its size limit. The recording plays once its next save lists it.
Expect only the few recordings over the limit.

Accepted risk: a delete erases its audio at once, about 1 hour later and about 24
hours later. A write that was allowed before the delete and lands after the last of
these stays in the bucket until the account is deleted. Nobody has measured how
often a write takes that long.

## External Go Batch hold for #29267

Keep [the incident file](../../config/incident-29267.txt) on HOLD. Both the
operator and controller must use a checkout containing the guard. Older writers
and direct Firestore access bypass it. The guard changes no serving defaults.

Record the evidence required in the incident file before asking for release
approval. Keep the notes prefixed with `# ` and replace only the last line
in a reviewed change. The final line must end in LF. Use the current document revision, the target as a Python
float (for example `1.0`), the writer's actor and the full audit reason including
any preflight override. The template is

```text
#29267 prod go-batch-bucket-percent revision=<revision> percent=<target> actor=<actor> reason=<reason>
```

Every production increase requires a match, including the initial grant. Any
ramp write consumes that revision. Use the regular preflight and verify the
result in history. Restore HOLD after use. Decreases, including rollback to
zero, do not require an entry.

## Go intake pause (`rollout_cohorts/go-batch-intake`)

`go-batch-bucket-percent` now decides only an owner's first move to Go. An
owner already `to_go` or `go` keeps new uploads on Go whatever the percent says,
and no percent change seals an epoch, copies receipts or parks anyone.
Zero percent therefore no longer stops Go for enrolled owners. The pause does.

The pause is the separate document `rollout_cohorts/go-batch-intake`, never a
name inside `_ramp` (older readers reject the whole `_ramp` document on an
unknown name):

```json
{"schema_version": 1, "environment": "prod", "open": true,
 "updated_at": "<UTC>", "updated_by": "<actor>", "reason": "<ticket>"}
```

Intake is open only while an exact production document has `open: true`. A
missing, malformed, mistyped or other-environment document, an unbound process
and a cold start are all paused. A read error serves the last observed value for
at most 120 seconds, then pauses. A pause or an open takes effect within about
30 seconds. While paused, Python and apid return the retryable 503 and the phone
keeps its audio; custody never moves. Owners already `to_python` keep today's
operator-driven path. The protected Step 0 owner is outside this control.

Merge this change LAST, then open at once. Today, at percent 0, a waiting owner's
retry is handed back to Python and the upload lands. After this change that retry
gets a 503 until an operator opens intake, so the gap between deploy and open is a
service gap for every enrolled owner (about 1,798 `to_go` or `go` owners were
enrolled at 2026-12-22 20:28Z). Sequence: the other three conditions for opening (#29738,
#29742, #29700) are live first; merge this change last; deploy the Python services with `backend-sync` last, then `apid`; prove all five
upload services below; open. Target 30 minutes from merge to open. The longest pause is 48 hours, by any route: newer app builds stop
retrying a file after 72 hours of refusals, so past 48 hours either open (at percent 0) or revert the deploy.

Release steps and the 2-hour limit. Deploying this change with intake paused answers every upload from an owner
already pinned `to_go` or `go` with a retryable 503 until intake opens (about 1,782 owners at 2026-12-22 21:40Z), so
the deploy is the last step and opening follows its readback at once:
1. The other three conditions for opening (#29738, #29742, #29700) are live and this change merges last. David approved
   this shorter list at about 23:52Z on 2026-12-22. He still approves the exact one-way change and is asked again before
   the lock is lifted: opening needs his recorded yes. Coalescing stays off and the five services are proven.
2. Deploy, then read the serving revisions (`SERVING:` receipts) of all five upload services. Also check by hand that
   workerd serves the revision with the required fixes: `go_batch_intake.py` proves only the five upload services
   (`UPLOAD_SERVICES`, `go_batch_intake.py:36-38`) and does not read workerd. Read workerd's serving revision (ready pod
   imageIDs) and confirm the merge commit is in it; write that `SERVING:` line on the issue before opening.
3. Open with `go_batch_intake.py` as soon as that readback is done. Target: opened within 30 minutes of the deploy.
4. If intake is still paused 2 hours after the deploy, do not wait longer. Opening at the live percent (0) is the
   fallback that keeps the one-way rule: owners already in Go continue whatever the percent says, and nobody new moves
   to Go because a first move needs the bucket. Uploads that Go still refuses (the follow-ups below) get a counted 503
   and stay on the phone. Opening still needs David's yes: if it has not come by then, ask again and, until he
   answers, have Release revert this deploy to the previous revision. A revert restores the old automatic handback at
   percent 0, so owners upload again through Python and none moves to Go; it is a revert, not a new move.
5. Never pause for more than this to "wait for a fix" with owners locked out: pausing is for stopping harm, not scheduling.

Conditions for opening: #29738, #29742 and #29700 live, then this change merged last (David, 2026-12-22 23:52Z).
Nothing else below is a condition: the items marked follow-up are watched after opening, not before. #29714, #29717,
#29720, #29753, #29743 (which absorbs #29728), #29751, the bounds fix, #29741, #29755 and #29734 are follow-ups.
Checks that still hold, besides the proofs below:
- Follow-up, not a condition: the Go sync-target parity change (agent a102e78926da5ffa8, branch
  `lane/go-sync-target-parity`). Until it is live `go_record_target` refuses uploads from owners already on Go, and
  because serving no longer starts a handback, percent 0 no longer gives them a way out. It makes Go accept
  `batch_sync_v1` conversations (any lane, language, partial, failed or `server_batch_only`). Still refused,
  by a counted cause (`omi_batch_pipeline_go_target_refusals_total{cause}`, log `event=go_target_refused`):
  gone, discarded, privacy, custom_stt, custody, source, device, session, lock, desktop, end_checkpoint,
  clock, outside_time, untrusted_clock, changed, unnamed_record, ineligible, byok, route_closed, other_owner.
  Watch `caller_owner` answers (about 20,000 in the 8 hours to 14:00Z) as well as `go_record_target`.
- Python upload coalescing stays off (`BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED` false or unset, and
  `BATCH_PIPELINE_PYTHON_INTAKE_REFUSE=true`; read at ro-prod 2026-12-22 about 21:50Z on `backend`,
  `backend-sync` and `backend-integration`) until a held group is checked by every first-move writer:
  `enqueue` declines for a non-Python pin, and `_claim` (Python) and `Enroll` (apid) refuse a first move
  while the owner's quota count is nonzero.
- Operator handbacks (`go_handback_start.py`, `go_handback_continue.py`) refuse unless Go intake is paused or
  the owner is outside the percent bucket.
- Follow-up, not a condition: Go saves playable audio for the uploads it transcribes. It never has; the fix is owned by
  agent a33e718bc05352265.
- Follow-up: before apid takes the sync-upload wave, it must accept `batch_sync_v1` targets for owners already on
  Go, with the same source, device, session, lock and time checks as Python's `sync_target_refusal`.
  Until then apid refuses those uploads (`backend-go/internal/adapters/syncintake/policy.go:330`).
  The load balancer sends `POST /v2/sync-local-files` to `backend-sync` today, so this is not a
  condition for opening intake now.
- Follow-up: the seal is not failing for a reason nobody has named. At 2026-12-22 21:30Z workerd's
  publication failures ran at about 2,300 an hour (causes `unknown`, `rejected`, `timeout`) and a
  privacy purge had been failing on `staging_delete` for about 3.4 days. Both stop an owner from
  sealing; see "Held audio and other seal blockers" below.

No older Python or apid revision may serve uploads: an older Python parks enrolled
owners at percent 0, and an older apid starts a handback. The upload services are Cloud
Run `backend`, `backend-integration` and `backend-sync`, GKE `backend-listen` (the same
Python image) and the Go `apid` workload. `backend-sync-backfill` is not listed: it
served 0 requests on 2026-12-22 and is being retired (SCA-9923). The script proves
each service itself with `backend/scripts/serving_has.py <sha> <service>` (add `--gke`
for `apid` and `backend-listen`) at the `ro-prod` tier; it must print `SERVING_HAS yes`
from the serving revisions' image digests, never from a build or the spec.

Owner pin check, after the last old revision has stopped and before opening (`ro-prod`,
aggregates only, no owner id): `python -m scripts.go_owner_pin_counts` from `backend/`. It
prints the count of `batch_pipeline_prod_owners` by `batch_engine` (`python`, `to_go`, `go`,
`to_python`) and the age of each `to_python` owner's last write in buckets, with how many hold
a receipt cursor. It never fails on `to_python`: a parked owner whose phone never returns is
harmless and finishes on its next retry, and serving never starts a handback. What must not
exist is an owner that retries and cannot finish. No counter carries an owner id, so the honest
signal is a trend over the last hour, read from Cloud Monitoring PromQL at `ro-prod` after the
last old revision stops: `omi_batch_rollout_failures_total{reason="custody_conflict"}` and
`{reason="handback_error"}`, `omi_batch_pipeline_go_handback_total{outcome="complete"}` against
`{outcome="pending"}`, and `omi_sync_upload_responses_total` for the branches `go_epoch_draining`,
`go_receipt_page`, `go_handback_unavailable` and `go_pin_changed`. Open when `handback_error` is
near zero, `custody_conflict` is flat at the level of owners already explained on the issue (a
conflict repeats at about one per retry, so a flat rate is a few owners, not many), and `complete`
is above zero or `pending` is falling. A rising `custody_conflict`, any steady `handback_error`,
or `pending` with no `complete` is an owner that retries and cannot finish: stop and explain it.
At about 21:16Z on 2026-12-22 (old revisions still serving) the count read python 1491, to_go
1782, go 0, to_python 477 (all external); ages <1h 58, 1-6h 78, 6-24h 97, 1-3d 129, >3d 115, 53
with a cursor. Over the day `custody_conflict` was flat near 29 an hour, `handback_error` 97 to
250 an hour since 14Z, `complete` 27 to 40 an hour, `go_epoch_draining` 3,400 to 5,000 an hour.

Before the deploy, read `GO_BATCH_RECORD_WAL_ROUTE` from each serving revision of every service that
serves uploads (Cloud Run `backend`, `backend-integration`, `backend-sync` by `status.traffic`
revision, and the GKE `backend-listen` deployment and its config map). An old revision with the
flag off lets coalescing accept an upload behind a Go pin (the Dec 17 and 21 custody conflicts).
At about 21:20Z on 2026-12-22 the three Cloud Run revisions (`...-pae4bd8e-70892`, `-71072` and
`-71055`, 100% each) had it `on` and `GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED=true`;
`prod-omi-backend-listen` had neither in its spec or config map, so the route is off there.
The new code checks the pin whatever the flag says. Roll every flag-off service before the others
or confirm it serves no sync upload routes.

Held audio and other seal blockers. An owner in `to_python` finishes only when its epoch seals,
and workerd seals only when the owner has no chunk in state `pending` or `reserved`, no session
with an unflushed publish or a missing summary, and no unfinished privacy purge
(`backend-go/internal/adapters/sessionstore/engine_seal.go:44-50`). A held chunk is
`state='pending'` with `ready_at='infinity'` (`allowance.go:24-28`): it counts. It leaves only when
the owner's plan is paid and the hold is released, or when its deadline passes, which is 6 days
after it was parked or 6 days after the staged object was created, whichever is earlier
(`allowance.go:25`, expiry at `compute.go:60`). So an owner in `to_python` with held chunks can
take up to 6 days to finish. That is expected, not stuck: do not count it against the opening rule
and do not repair it. What is stuck is a seal blocked by something that never clears (a purge or a
publish that fails every pass). Read those by their counters, not by owner:
`omi_session_privacy_oldest_pending_purge_age_seconds` (should not grow for days),
`omi_session_privacy_purge_failures_total` and `omi_go_batch_publication_failures_total` by `cause`.
Reading at 2026-12-22 21:33Z (SELECT-only login, so session_engine_seals and
session_privacy_purges were not readable and unfinished purges are not counted): of 3,706 owners with
an external receipt, 883 hold audio and 14 have a chunk still moving, 12 have an unflushed session (the
only 12 such sessions, one per owner; two pods retrying each every 30 seconds is about 2,900 tries an
hour, which accounts for the publication failures), and 2,759 have none of these and should seal on
their next retry (50 are blocked only by an unflushed or unsummarized session, an over-count that
includes native records). Held audio is the main blocker. A hold parked at that time clears by
2026-12-28 at the latest. A steady `handback_error` or `custody_conflict` among the 2,759 clear owners
is a real bug, not a wait. Counts only, no ids: run the aggregate query with the SELECT-only login.

While intake is open the drain no longer decides. Each upload retry of a `to_python` owner that Go would take
as a first move copies its receipts and returns it to Go at the next epoch (`settle_parked_go_owner` in
`backend/database/batch_engine_pin.py`); held and unpublished audio finishes in the old epoch
([why this is safe](../listen_pusher_pipeline/changes/2026-12-23-go-parked-return.md)). An owner with
cloud sync off, whom Go refuses, goes to Python the same way. Owners on BYOK, outside the percent, with a held
coalescing group, or with any other privacy refusal still wait for the drain, and an unfinished purge still
blocks everyone but `restore` waits. workerd must serve the early seal first: until then Python falls back to
the old form. Watch it with:
- `to_python` from `python -m scripts.go_owner_pin_counts`: the owners still parked. No metric holds this count.
- `omi_batch_pipeline_go_handback_total{outcome="returned_to_go"}`: owners returned, and `complete` for Python.
- `omi_sync_upload_responses_total{branch="go_epoch_draining"}`: the refusals this removes; it should fall close to zero.
- `omi_batch_rollout_failures_total{reason="handback_error"}`: falls by the share that is cloud sync off.

An owner moves only when their phone retries, so an idle one stays counted.

`backend-listen` likely serves no upload route. Evidence: at 2026-12-22 21:20Z
`omi_sync_upload_responses_total` existed only for Cloud Run `backend` and `backend-sync`, none from
the GKE `backend-listen` pods, and its `omi_batch_rollout_failures_total` was 0 over 6 hours. Read
that again before the deploy (the same query over 6 hours); if it shows upload responses, treat
`backend-listen` as an upload service whose route flag is off and roll it first.

To open or pause use `backend/scripts/go_batch_intake.py` (prod-operator tier,
dry run by default, compare-and-set on the current document, prints before and
after). Opening requires `--confirmed-revisions` with a proven source SHA for each
of the five services above, and the script re-reads what is serving and refuses if any differs. It also refuses unless the last non-empty line of `backend/config/incident-29267.txt` is the reviewed opening entry below, written by the same actor. The confirmed revisions are recorded in the document. The script targets Firestore database `omi-uc1` and prints it. Pausing never needs it.

The opening entry is a line of its own, separate from the percent-increase entry and from HOLD
(trailing text, a missing final newline, a different actor or an unreadable file all refuse):

```text
#29267 prod go-batch-intake OPEN actor=<actor> ramp-revision=<live revision of rollout_cohorts/_ramp> date=<UTC YYYY-MM-DD> reason=<ticket and why>
```

The line is good for one opening: the script refuses it unless the revision equals the live ramp revision and
the date is today (UTC), and it records the line's hash in the document, so the same line cannot reopen intake after
a pause. Write a new reviewed line for every opening. Replace the last line of the file; never add below it. The line
starts `#29267`, not `# `, so if it stays above a later percent-increase entry the increase is refused (the
percent guard requires every earlier line to start with `# `). Remove it when you write that entry.

Before opening, re-read the `backend-sync-backfill` request count (Cloud Monitoring
`run.googleapis.com/request_count`, `ro-prod`): it must still be 0, because the deploy
action still deploys that service and it is not in the proven list. The script also
refuses any SHA that does not contain this change (`backend/scripts/go_batch_intake.py`
must exist at that commit), so an older build that serves everywhere cannot pass.

```text
go_batch_intake.py --state open --actor <actor> --reason "<ticket> <why>" \
  --confirmed-revisions apid=<sha>,backend=<sha>,backend-integration=<sha>,backend-listen=<sha>,backend-sync=<sha> [--apply]
go_batch_intake.py --state paused --actor <actor> --reason "<ticket> <why>" [--apply]
```

An operator handback (`go_handback_start.py`, `go_handback_continue.py`) works at any
percent and ramp revision: the signed request names the revision, which must equal
the live one, and the lock is the authority.
