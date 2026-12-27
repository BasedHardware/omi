# Support operator CLI (`omi-support-ops`, `scripts/support/ops.py`)

Not the read-only support harness (`omi-support`, [support-harness.md](support-harness.md)),
which a support person runs with their own Firebase session. This CLI runs on operator
cloud credentials and is the audited operator path for holds, retention checks, DSAR exports and
account operations. The support bot reaches the same commands over HTTP through the
internal `omi-support-api` Cloud Run service ([support-api-cloud-run.md](support-api-cloud-run.md)).

The one audited path for support work that touches customer data: legal holds,
retention checks, DSAR exports and allowlisted account operations. Support staff
do not run it with personal credentials; a support operator agent runs it on
their behalf, and every run is attributable.

## Rules

- Every command needs `--ticket` (the Intercom conversation ID or issue reference), `--actor` (the
  person who asked) and `--reason` (one line, no customer content). `--agent`
  (or `SUPPORT_AGENT_ID`) names the identity that ran it.
- Hold, retention, export and summary commands first write `support_actions/{action_id}` and
  then finish the record with `outcome` `succeeded` or `failed`. If the audit write fails, the
  command does not run. The audit document never contains customer content:
  only counts, states and digests.
- Writes are dry runs unless `--apply` is passed.
- Credentials: the operator's ADC. Today that is the `prod-operator` agent tier
  (`source ~/.local/bin/gcp-agent-env.sh prod-operator`); the dedicated support
  operator service account replaces it once provisioned. Never a human login.
- Database: production customer data is in the named Firestore database `omi-uc1`; the
  default database denies reads and writes since 2026-12-06 (SCA-6184). The operator's ADC
  does not select it by itself, so export both data-plane variables below. Without them
  the CLI stops before the audit write and prints the two exports. Do not set
  `FIRESTORE_DATABASE_ID` in an operator shell: on ADC the client then refuses to build.
- `dsar export` is the exception: it reads account content through the backend's default
  client, which the variables below do not move. On operator ADC it still fails on the
  fenced database.

```bash
cd backend
export OMI_FIRESTORE_DATA_PLANE_PROJECT=based-hardware
export OMI_FIRESTORE_DATA_PLANE_DATABASE_ID=omi-uc1
python scripts/support/ops.py --ticket 215476871538429 --actor "Aryan Gupta" \
  --reason "DSAR litigation hold" --agent support-vm hold status <uid>
```

## Upload status

`uploads status <uid>` is read-only and rejects `--apply`. Use the ticket, actor, reason and agent flags above
and set `OMI_ENV_STAGE` for the deployment. It counts stored sync upload receipts for one account, excluding
owner cancellations. Dates are UTC creation times of the receipts. A receipt can span many pieces.

- Finished means the ledger marked the upload completed. It says nothing about visibility on Home.
- Waiting at the gate means all remaining pieces have results and at least one is provider backlog.
  This reports the queue, without checking whether the live release gate is open.
- Held includes partial receipts, allowance and vendor holds, privacy blocks and parked or quarantined work.
- Failed includes failed receipts, missing artifacts and dead jobs except retained holds.
- Other work is processing. Unresolved or foreign piece references show as unknown.

`truncated` means the scan reached its limit of 10,000 receipts in document order.
Then `newest` is null, and group dates and counts cover only the scanned receipts. At most 20,000 distinct job documents
are read, newest uploads first. When `pieces_capped` is true, unexamined jobs also count as unknown.
The command never polls or retries an upload.

## Legal holds

A legal hold blocks Omi's destructive paths for one account (the app delete route only; the developer API conversation delete does not check holds yet): account wipe,
conversation deletes (cascade or not), memory deletes, batch purges and
retention sweeps. It never blocks product access (P7 Decision 4). A held user
can still delete a conversation in the app: it disappears for them at once
(hidden + tombstoned, `X-Omi-Delete-Outcome: held_deferred`) and is physically
kept until the hold is released. A hold released while such a delete is in
flight falls through to the normal delete.

| Command | Effect |
| --- | --- |
| `hold status <uid>` | Hold document, deletion gate, account-deletion state, hold events, deletes made while held |
| `hold place <uid> [--review-by YYYY-MM-DD] --apply` | Places (or refreshes the audit fields of) a hold; default review in 180 days, at most 730; verifies the fence afterwards; sets a GCS temporary hold across the account's `syncing-local` and batch staging objects via paginated scans, including hidden versions that its age rule will erase (idempotent, rerun to cover new objects; see [support-api-cloud-run.md](support-api-cloud-run.md#legal-holds-and-the-staging-bucket)) |
| `hold release <uid> --apply` | Releases; verifies deletion is permitted again; clears only the staging and `syncing-local` holds `place` set; reports follow-up |
| `hold list [--all]` | Active holds, with `review_overdue` and `missing_audit` flags |

Placement contends on the same per-account gate as deletion: it is refused
while an account wipe or another destructive operation is running
(`DestructiveOperationInProgress`). Retry after it finishes.

Holds are account-wide. The hold document keeps `ticket`, `reason`,
`placed_by`, `placed_at`, `review_by` (and `released_by`, `released_at`,
`release_reason` on release); `legal_holds/{uid}/events/{id}` keeps every place
and release. Holds written before this CLI have no audit fields; `hold list`
flags them as `missing_audit`, and `hold place` on them backfills the fields.

### Hold release follow-up

- Cascade deletes made while held keep their erasure obligation. The runner
  finishes it `held`, re-checks hourly, and erases after release. Nothing to do.
- Non-cascade deletes made while held arm no erasure (the runner only performs
  cascades). `hold release` reports them under `held_deferred_deletes` with
  `erasure_armed: false` and prints a `follow_up` line. Their physical erasure
  is still owed after release. Until a `hold erase-deferred` command exists
  (tracked on SCA-3339), file the list on the ticket and the SCA issue. Do not
  erase by hand. If the tombstone scan reports `capped`, deferred deletes past
  the cap are not listed; escalate on SCA-3339 before closing the ticket.
- A held cascade delete does not cancel the conversation's action-item
  reminders until its erasure runs after release; the conversation itself is
  hidden at once.
- Chat attachments a user cleared while held (the `users/{uid}/files` rows with
  their text, and the provider copies) are kept. Their erasure is still owed
  after release; they go with the account.

### Kill switch

`LEGAL_HOLD_DEFER_SINGLE_DELETE=false` on the backend restores the previous
delete behavior for held accounts: a non-cascade delete physically erases, and a
cascade delete is answered `409 account_gate_busy`.

## What a hold does not cover

- Firestore backups and point-in-time recovery expire on their own schedule
  (7-day PITR, 28-day weekly backups at the time of writing). A hold does not
  extend them.
- GCS lifecycle rules (for example `playback/` deleted at 30 days in
  `omi-private-cloud-sync`) are bucket-wide. To keep specific objects, take a
  sealed copy (a GCS object `temporaryHold`) or a DSAR export.
- Logs, third-party processors (STT, LLM, vector stores) and data the user
  holds on their own devices.

## Deletion requests

A mark for an account whose owner asked for deletion while that deletion has not started yet. Set it only
after the owner confirmed from the account's own email address that the whole account goes. A request to
erase only some data gets no mark: that person keeps using the account. `--ticket` must be the case number.

| Command | Effect |
| --- | --- |
| `deletion-request set <uid> --whole-account --apply` | Sets the mark; refused without `--whole-account` and if the deletion already started. A second set keeps the first date and case number |
| `deletion-request clear <uid> --apply` | Takes it off when the owner changes their mind; the next mass send includes them again |

The mark only leaves the account out of mass and marketing pushes and emails (`utils/mass_sends.py`): wear
reminders and lessons, silent-device pushes, the new-owner price reminder and the day-3 email. It erases
nothing, blocks no access and changes no legal hold or subscription. Service messages still go out. The output
names no account, no API returns the mark, and the account wipe erases it.

## Deleted time

**Do not set a time on a real account, and erase nothing because of one, before the Chief of Staff has said yes for that
account.** Each account needs its own yes. Until then use `set` only on our own test account.

For an owner who asked to erase a period, or everything so far, and keeps the account. Sound recorded in that time that
arrives later stays on the phone, or waits before transcription, and is listed for a person. Set it only on such a
request: never because somebody deleted conversations in the app, never for a request to delete the whole account, and
not on an account whose data may not be erased. `set` refuses an account under a legal hold, also when the hold cannot be
read; `let-through` and `lift` work, because they only let sound in.

| Command | Effect |
| --- | --- |
| `deleted-time show <uid>` | The `switch`, the deleted times with their `index`, what was let through or taken back, the `revision` a change needs, `erase_nothing_before` and what else to know |
| `deleted-time held <uid> [--after <next>]` | What waits: time, length, device and reason, nothing of what was said. `from` and `before`, or `item`, are ready for `let-through`. `too_old` is a file that only its age stops: it waits until somebody lets it through, also after `lift`. `copy_kept_until` is the clock of a `piece` on the Go servers. `connection` is a device's first live connection since. 500 on a page: go on with `next` until `complete` is true |
| `deleted-time set <uid> --everything --before <time> --revision R --apply` | Everything recorded before that time |
| `deleted-time set <uid> --from <time> --before <time> --revision R --apply` | Only that period. Times need a zone and must end at least 24 hours ago. For named recordings set one period each |
| `deleted-time let-through <uid> --from <time> --before <time> --revision R --apply` | Accepts what lies whole in this time, at any age and also without a sure date. `opens` lists everything that waits now and would go on. A time knows no device: what another one recorded then goes on too, also what it has not sent yet |
| `deleted-time let-through <uid> --item <item> --revision R --apply` | The same for one thing that has no time |
| `deleted-time lift <uid> --index N --revision R --apply` | Takes one back, and only that one: what another time covers as well goes on waiting. Its sound is accepted again: from the server within an hour, from the phone within a day if the app syncs |

`set` for a time that already stands ends everything that was let through of it, and the hour starts again. Any `set` ends
what was let through by `item`.

Look twice: run the change without `--apply`, compare the times with the owner's own words, then run it again with
`--apply` and the `revision` printed under `before`. Check the account id against the ticket: a wrong one holds a
stranger's sound until somebody lifts it.

The order for one account:

0. Check that **every** server that takes or sends sound runs a version with this feature and has it on. This command
   cannot see that. A time that one server does not know is not in force: do not set it, and erase nothing. Check too
   that **every phone** runs a build containing `c0163870` and has on-device queue isolation active. Verify the
   effective value of `mobile-on-device-queue-isolation-disabled` is false on each phone. A refusal can otherwise
   block the remaining transcripts. If either check fails or is unknown on any phone, leave the account unchanged.
   Verify that the alert is installed and routes to an operator across every service.
1. `set` the time and wait until `erase_nothing_before`, an hour later. Require a full hour with zero `old_list` alarms
   across the fleet after setting the time before treating it as active or starting erasure. Restart the hour after any
   such alarm. If monitoring is incomplete, stop. The optional 30-minute fallback is disabled in this build and requires
   explicit approval from the Chief of Staff before enabling it.
2. Look at the 24 hours after the time ends, and at every device already connected when the time was set or first connected since. Check its first 10
   minutes, or all of it with an own transcription provider. A device that lost its connection sends older sound then,
   and it is dated as it arrives. If you cannot tell, do not erase, and ask.
3. Erase everything recorded before the time, by its recording time, and check that it is gone. The command erases
   nothing, and hides nothing that is already stored.
4. Run `held` each day for 90 days. Decide about each `piece` within three days. The clock of a `piece` on the Go servers
   is `copy_kept_until`: seven days after its stored copy was last written, not after it was listed. The server writes the
   copy anew each day while it waits, so the date moves on. If it is less than four days away, or the alarm says
   `not_renewed`, tell Infra the same day. If the account is unreadable, check deadlines and escalate immediately. Do not
   release or erase anything until the account can be read. A `piece` without this date is not deleted by age. A `file` waits on the phone. An
   operator alarm (`backend/deploy/monitoring/deleted-time.alert.json`) comes with each device's first live connection.

**A time that is not proven is neither published nor erased.** So sound up to 24 hours outside a deleted time waits too,
and all sound without a proven date, for as long as the time stands: a recorder that lost its clock, files from the Mac
app, uploads that were on the servers before the time was set or came within the hour after it, text that a phone made
itself, and text from a sender that does not name itself as our Mac or Windows app. All of it can be new: read `held`,
also an hour after `set`, and let through what is. If neither the owner nor the date can tell, it stays where it is.

**Once a real time is set, `DELETED_TIME_ENABLED` stays `on` in every service, and no version from before this feature is
deployed.** Either would let old sound back in. If one person's sound must flow again, `lift` that time instead. If a
version had to be rolled back all the same, look for sound of the deleted time that arrived meanwhile.

`switch` is the setting where the command runs, not of the servers. Without it `ops.py` knows only `show`.

## Retention check and DSAR export

`retention check <uid> (--conversation <id> | --month YYYY-MM)` lists what
survives for those conversations: Firestore records, audio objects (live,
noncurrent and soft-deleted), hold and gate state, and backup coverage. It is
read-only.

`dsar export <uid> --approval <intercom note id> --apply` builds the same content
as the in-app "Export All Data", plus retained audio, as a zip with a SHA-256
manifest in `gs://based-hardware-privacy-exports/<ticket>/`, and returns a V4
signed URL (7 days at most) signed through IAM, with no key file. Send the link
only to the account's verified email. The support owner approves each export on
the ticket; the agent checks the uid matches the ticket's contact first.

Load the production Redis settings before running the export: `REDIS_DB_HOST`
and `REDIS_DB_PORT` must match the shared production plugins Redis target in
`backend/deploy/runtime_env/prod.overlay.yaml` (currently
`redis-13151.c1.us-central1-2.gce.redns.redis-cloud.com:13151`), and
`REDIS_DB_PASSWORD` (plus `REDIS_DB_USERNAME` when configured) must come from
the production operator secrets. The command refuses an unset, local, or dev
Redis target or a missing password. Plugin-state reads use bounded Redis
timeouts.

## Account operations

`account summary <uid>`: profile basics, plan, hold and deletion state. Write
operations are added one at a time after review. Deletes and refunds are never
offered here.

### Correct a stale canceled Stripe plan

`account correct-plan` operates on one owner (`--owner`) or a committed file
with one owner per line (`--owners-file`). It requires a ticket, actor, reason
and the UTC packet date (`--since YYYY-MM-DD`). Use the private triage checkout
with directory mode 0700, and store all input lists and receipts under
`packets/`. Keep owner arguments out of shell history and transcripts.
Set `OMI_SUPPORT_TRIAGE_ORIGIN` to the approved private Forgejo SSH URL.
The command checks this against the checkout’s effective fetch and push URLs.
The command prints counts and Firestore document reads. The private JSONL
receipt contains the per-owner plan diff and the audit mapping.

Supply the restricted live `STRIPE_PLAN_CORRECTION_READ_KEY` from the operator credential loader.
The command sends Stripe GET requests. It changes the Omi subscription plan
and clears a verified stale price in the same transaction as the audit.
It preserves the subscription association for late payments. It checks the
owner’s current Stripe customer and canceled subscription, other subscription authority, invoices,
charges, pending checkout, legal holds and deletion markers. Missing or
conflicting evidence stops the affected owner. Stripe evidence is refreshed
immediately before the Firestore transaction. The transaction fences the
profile and hold/deletion documents within Firestore. Stripe and Firestore
have separate transaction boundaries. Discovery covers the Omi billing
customer and historical Stripe customer or subscription metadata tied to
the owner. Stripe does not index Checkout Sessions by owner. Before apply,
resolve any known checkout or customer without one of those bindings
through the private support workflow.

1. With the `ro-prod` tier, run `account correct-plan` without `--apply`.
   Use a new packet-relative path for `--receipt`. Review the results privately,
   then commit and push the dry run to `main` on the private Forgejo origin.
2. Use a reviewed, merged CLI and the `prod-operator` tier. Fetch the private
   origin, select the canary, then run with `--apply` and
   `--dry-run-receipt` pointing to the committed dry-run receipt (up to
   24 hours old). Use a distinct `--receipt` for every invocation.
3. Before the canary, confirm the serving entitlement readers cannot reload
   the stale paid price. An already-Basic record with a stored price needs
   private eligibility review. Verify the canary projects Basic with a matching
   audit, a corrected count of one, and zero failures.
   Apply batches of up to ten ready owners. Stop on any failed batch or any
   newly pending checkout or unclear guard. Commit each receipt to the private
   origin. The Firestore plan and per-owner content-free audit are written
   together. A prepared receipt entry with no verified result means the
   outcome needs reconciliation before retrying.
4. To roll back one owner, supply `--rollback-receipt` pointing to the
   committed apply receipt and use the same ticket and list date. Dry run
   first. With `--apply`, the command restores the previous plan and price
   state only while both audit digests and the Firestore version still match
   the original correction and the current guards pass.

Set `OMI_SUPPORT_CORRECT_PLAN_ENABLED` to `false`, `off`, `0` or `no` to
disable plan writes from this command.

## Transcription credit

Gives one account extra managed transcription, spent only after the plan's
monthly allowance runs out, for live and batch alike, until it expires
(default 30 days, at most 90). Use it when a customer's recordings are parked
behind the cap and support has decided to process them (ruling: David
2026-11-27, SCA-5263). There is no size limit; the audit record is the control.

```bash
cd backend
source ~/.local/bin/gcp-agent-env.sh prod-operator
export OMI_FIRESTORE_DATA_PLANE_PROJECT=based-hardware
export OMI_FIRESTORE_DATA_PLANE_DATABASE_ID=omi-uc1
export OMI_ENV_STAGE=prod  # the parked-audio scan reads batch_pipeline_prod and refuses without it
python scripts/support/ops.py --ticket T --actor A --reason R transcription-credit status UID
python scripts/support/ops.py --ticket T --actor A --reason R transcription-credit grant UID --hours 32
python scripts/support/ops.py --ticket T --actor A --reason R transcription-credit grant UID --hours 32 --apply
python scripts/support/ops.py --ticket T --actor A --reason R transcription-credit revoke UID GRANT_ID --apply
```

- `status` and the dry run print the plan allowance, usage this month, the
  usable credit, and the account's parked batch units and seconds.
- The grant records the month's usage at grant time, so usage before the grant
  never spends it, and a month reset never hands it out again. `grant` refuses
  when this month's usage is unreadable (no baseline), or when the parked scan
  was truncated, unless `--allow-partial`.
- A malformed stored credit counts as no credit. `status` lists its keys;
  `revoke UID KEY` removes the bad key without parsing the rest.
- Held batch work is released all at once per account, at the account's next
  hold check (about 5 minutes; the command never touches held jobs). Usage is
  metered after admission, so `--apply` refuses a grant smaller than the parked
  audio unless `--allow-partial` accepts the overrun.
- Releasing parked work also runs Omi's summary and memory processing for those
  conversations (that gate passes the cap by default); the grant covers STT only.
- Usage displays stay plan-only: the app still shows the plan's minutes as used
  while recording works on the credit.
- Each command writes one `support_actions` record; the grant is stored under
  that record's action id in `users/{uid}.support_transcription_credit`.
- A retried `--apply` after a timeout makes a second grant. Run `status` first.

### Kill switch

`SUPPORT_TRANSCRIPTION_CREDIT_ENABLED=false` on the admission services
(backend, backend-sync, backend-integration and the batch workers) makes
admission ignore every stored credit without erasing it. Work already admitted
still completes.

### Apple and Google sign-ins on separate accounts

When Apple and Google sign-ins point to two established Omi account IDs,
each account keeps its own subscription, recordings, conversations, and
integration grants. Mobile linking keeps the original session active when
the new sign-in method already belongs to another account. Guest migration
uses a separate flow with proof tied to the anonymous source account.

1. Help the customer sign in to the original account on a client that offers
   its original sign-in method. For an Apple account, use **Sign in with
   Apple** and the same Apple Account. If a device has unsynced recordings on
   its current account, keep that session active and use another supported
   client, or let the current account's recordings sync before signing out.
2. Ask the customer to verify their plan and open a conversation they recognize
   on the original account. Existing integrations stay with the account that
   authorized them. To connect an integration on the original account, have
   the customer verify the active account before granting it access.
3. If Support needs to verify both accounts, use the existing private ticket.
   Have the requester demonstrate a fresh sign-in to each account separately
   using its provider. In the mobile app, **Settings → Account → User ID**
   copies that session's account ID. Use the audited `account summary <uid>`
   for each independently verified ID to confirm the recorded plan and account
   state. Treat copied IDs, emails, relay addresses, and screenshots as lookup
   evidence only. The requester enters credentials with the provider and
   shares only the account IDs through the private support channel. If control
   of either account remains unclear, leave both accounts in place and escalate
   the verification privately.
4. Keep both accounts intact during recovery. Before any support-assisted
   account change, record explicit consent in the private ticket for the
   affected accounts, the specific action, and its expected effects. Then use
   an approved operator procedure for that action.

## Early recordings

A recording without a trusted date that seems older than the account's first pairing is closed, because it may be from
someone who used the pendant before. When the owner misses their own recordings, find out which ones are theirs. Write
the ids of exactly those into a file, one per line, and open them:

```bash
python scripts/support/ops.py --ticket T --actor A --reason R early-recordings status UID
python scripts/support/ops.py --ticket T --actor A --reason R early-recordings open UID --recordings FILE
python scripts/support/ops.py --ticket T --actor A --reason R early-recordings open UID --recordings FILE --sha256 SUM --apply
python scripts/support/ops.py --ticket T --actor A --reason R early-recordings undo UID --apply
```

- There is no way to open a whole account. Everything that is not on the list stays closed, and later recordings are
  judged by their date as before.
- List recordings, not the cards made from them. A card opens only when all of its recordings are open; the dry run
  counts the cards that would open and those that stay closed.
- `open --apply` is always refused for now: the rule for proving that a recording is the owner's own is not approved
  yet. The change that brings the approved rule opens the command. The dry run, `status` and `undo` work.
- The dry run prints the checksum of the list. `--apply` needs the same one, so an approval holds for one list only.
- One entry that is deleted, on hold, a card, or not closed as early refuses the whole list.
- Opened recordings appear as they are stored: nothing is summarized, sent or indexed for search.
- `undo` closes everything that is open on the account. Neither command erases
  anything, sets an expiry date or prints an id. A card that is rebuilt while it is closed gets the usual expiry date.
- A stopped `open` or `undo` can be run again; it goes on with what is left.

How the servers treat these recordings: `backend/docs/listen_pusher_pipeline/changes/2026-12-26-recordings-before-pairing.md`.
