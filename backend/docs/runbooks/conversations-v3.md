# Recording-derived conversations v3

The code default is `CONVERSATIONS_V3_STAGE=beta`; the deployed source (`runtime_env/_base.yaml`)
is `all` (step 2 below; it was `cohort` on 2026-11-17 and `beta` from 2026-11-18). Change the stage
only there, never by a live-only env edit, which the next workflow deploy would revert. Rollback is
the source back to `beta` (TestFlight-seen owners) plus a train. `CONVERSATIONS_V3=off`
stops marking new mobile pendant documents. Stages are `cohort`, `beta`, `all`;
`rollout_cohorts/conversations-v3` is for named qualification accounts. Admission
needs a v3-capable app: only those builds call `GET /v1/conversations/live`, on any
channel, which refreshes the 14-day `conversations_v3:client_capable:{uid}` marker
(`utils/conversations/v3/client_capability.py`). Beta also needs the shared, refreshed
14-day episode client-seen marker (TestFlight); `all` needs only the capable marker.
The episode marker alone is not proof: code before #25500 wrote it for store-channel
episode callers too. Owners whose apps all predate v3 keep legacy intake: their builds
would show the raw recording a capture ends with as a blank card that 404s. An owner
with a v3 app on one device and a pre-v3 app on another gets that card on the old device.

Before a stage or kill-switch move, and before each service in its move order, check live prod against
`backend/deploy/activation/conversations-v3.yaml` (services and minimum commits, order, env, gateway
lanes, queue, scheduler jobs): `activation_collect.py` then `activation_check.py`; see
`backend/deploy/activation/README.md`.

Provision the dedicated queue on dev/prod before enabling admission; the prod
ops manifest declares its bounded concurrency/retry policy. The same stage must reach backend/API, backend-listen (including realtime role),
backend-sync, backend-sync-backfill, sync-backfill-worker, backend-integration,
and pusher wherever their deployed image can create or finalize pendant rows.
The desktop backend reads the code default (`beta`): it mounts no conversations or
episodes router, so no capability/episode response depends on it, and its desktop
creates remain one-to-one. A desktop route that reads the stage must first carry it. Refresh the runtime image/service census
before rollout. `backend/deploy/runtime_env/_base.yaml` is the shared stage
source; composition binds Cloud Run services/jobs directly (not desktop), and
backend-listen/pusher through the generated shared ConfigMap. The uninstalled
sync-backfill-worker pilot references that ConfigMap. STT-only parakeet workers
do not create/finalize/read conversation documents. A stage edit must be composed
and deployed to every relevant role; no runtime source was changed outside this
worktree. Leave `CONVERSATIONS_V3_FIRST_APP_BUILD` unset in source. At rollout,
lead2 sets it through the shared runtime source from the first TestFlight build
containing this PR; unset/invalid yields unknown and cannot qualify deletion evidence.

## Stage queues

Rollout switch `stage_queues` (Omi flag store rule, per account, default off; one reader,
`utils/conversations/v3/handoff.py`). It chooses whether background summaries and memories run in their own
stage queues or inline; user-End wakes (`manual_end_id`, `native_manual_ready`, `finish_wake`) route onto
`conversations-v3-user` regardless of `stage_queues` (falling back to `conversations-v3` on enqueue failure).
Design and evidence: `backend/docs/listen_pusher_pipeline/changes/2026-11-30-v3-builder-stage-queues.md`.

| Queue | Carries | Handler |
|---|---|---|
| `conversations-v3` | builder wakes: grouping, outline, title | `POST /v1/conversations-v3/reconcile` |
| `conversations-v3-summary` | one conversation's first summary and derived effects | same route, payload `stage: summary`, `cid` |
| `conversations-v3-memory` | the lowest priority, work nobody waits for: one conversation's memory extraction, and the rewrite of an automatic conversation's summary (`v3_rewrites` > 0, not user-ended) | `POST /v1/conversations-v3/memory`; a rewrite is a reconcile-route task with `stage: summary` |
| `conversations-v3-user` | wakes that carry a user's End (grouping and that conversation's summary in one task), and the summary task, first or rewrite, of a user-ended conversation a background pass found owed | reconcile route, payload `lane: user` or `stage: summary` |

Size the memory queue for both of its loads: one extraction per summarised conversation plus the rewrites
(`omi_conversations_v3_summary_writes_total{kind="rewrite"}` against `kind="first"`).

Order of a rollout:

1. **Create the queues.** They are declared with `enabled: false` in `backend/deploy/ops/prod.yaml` (and
   `staging.yaml`); set `enabled: true` and let the config-train create them. Until they exist every hand-off
   to them fails and the stage runs in the task that tried, so an admitted account behaves as with the switch
   off, and `omi_fallback_total{component="conversations_v3",from_mode="stage_queue"}` rises.
2. **Confirm memory redrive readiness.** The production Firestore index for the `conversations` collection
   group's `v3_memory_pending` field must be READY before deploying a revision with the memory sweep.
3. **Deploy before admitting.** `backend-sync` must serve the memory route before any account is admitted.
   An older revision answers 404 to memory tasks and runs a whole builder pass for a summary task. Deploy
   the user-End producers (`backend`, `backend-listen`, `pusher`, `backend-integration`) with the stage
   routing code so those wakes reach the user queue.
4. **Admit accounts** with `scripts/omi_flags.py set stage_queues --active --allow <uid> --reason "<ticket>"`,
   then use `--rollout` to increase the percentage.

Watch: queue depth and oldest task age of the four queues; `omi_conversations_v3_stage_handoffs_total{stage,mode}`
(`enqueue`, `run`, `run_after_refused_enqueue`); `omi_conversations_v3_memory_extractions_total{outcome}`
(`extracted`, `superseded`, `retry`, `dropped_exhausted`, `dropped_ineligible`, `fenced`, `redriven`,
`redrive_fallback`, `redrive_failed`);
`omi_conversations_v3_end_to_summary_seconds` by `end`.

Rollback by deactivating the rule. Existing summary and memory tasks still serve their committed obligations.
The five-minute sweep redrives old, unclaimed memory markers for active accounts and conversations
regardless of the flag. Claims and stale sweeps retire markers transactionally while deletion still fences
the source (`fenced`). Its task names are separate from normal hand-offs, so retention of an exhausted task
name cannot block recovery.
The sweep tries the memory queue first (`redriven`) and uses the builder
queue when the memory queue returns NotFound (`redrive_fallback`). Any other enqueue failure, including
failure to create the fallback task, increments `redrive_failed` and leaves the marker for a later sweep.
Repeated `redrive_failed` across sweep intervals warrants checking queue availability and dispatch errors.

Before rolling back to an image older than the memory route, deactivate the rule, confirm there are no pending
or retrying memory deliveries on either queue, and confirm the sweep is no longer redriving work. A pre-split
revision answers 404 to memory tasks and runs a whole builder pass for a summary task. After an emergency
rollback, return to a memory-capable image to resume recovery of outstanding markers.

Both stage counters are exported from `backend-sync` (its sidecar keeps an allow-list,
`backend/deploy/cloud_run_gmp_sync.yaml`).

Memory extraction for a conversation is tried at most five times (`MEMORY_MAX_ATTEMPTS`), then the marker is
dropped and counted (`dropped_exhausted`): unlike before the split, a memory failure no longer fails the
conversation's summary.

## Reconcile pass budget

Cloud Tasks reconcile deliveries share a 120-second monotonic budget across builder passes, inline
summaries and subsequent work. A leased background summary with Flex headroom can extend that pass
once by 42 seconds (162 seconds total). Retries and later rows share the same deadline.
See the [Flex budget](conversation-flex-replay.md). Outline and notes model waits use the remaining budget. Admission of
additional work pauses at a safe boundary, and the route returns HTTP 409 `policy_defer` to retry the
original payload. A delivery that settled a summary before the budget ran out instead re-creates the task 3 s ahead
(`CONTINUATION_DELAY_SECONDS`) so the current handler unwinds cleanly, on the queue that delivered it—or back
onto `conversations-v3` with `lane='user'` stripped if a `conversations-v3-user` delivery yielded on
background rows after its manual Ends settled—and answers 200 `continued`; a refused name, a failed create
or missing Cloud Tasks headers keep the 409
([change note](../listen_pusher_pipeline/changes/2026-12-13-budget-yield-continuation.md)). Rows a user ended
are written first on every lane, so an End that lands during such a chain is written on the next pass.
Leases stay with admitted synchronous work until it settles, so an in-flight transaction
or derived effect can extend the response past 120 seconds. Settled outline cache entries and durable
processing markers let the next delivery resume. Watch
`omi_conversations_v3_reconciles_total{outcome="budget_yield"}` alongside task wall time and retry rates.
Set `CONVERSATIONS_V3_PASS_BUDGET=off` on backend-sync to roll back the pass budget.

## Fewer database requests per pass

Three per-account experiments (Omi flag store rules, default off) make the live builder pass read and write
less without changing what it plans: `lean_builder_pass` (lease bookkeeping, pending rows read once, batched
reads), `outline_context_on_demand` (the outline prompt's account background is read only when the model is
asked) and `tombstone_check_written_rows` (the commit looks up tombstones only for rows it writes, and for
absorbed, retired and settled rows as before; a planned row it leaves unwritten is no longer looked up).
Design, the two declared differences in outcome and the evidence:
`backend/docs/listen_pusher_pipeline/changes/2026-12-01-v3-builder-fewer-requests.md`.

- Admit accounts in that order. `tombstone_check_written_rows` changes the commit's deletion guard: no account
  is admitted to it, the internal cohort included, before the owner of conversation deletion has reviewed and
  agreed it.
- Watch shares and rates per committed pass, never raw counts. These counters grow with traffic and carry no
  account label, so admitted accounts cannot be picked out: compare the whole fleet with the same hours before
  the rule, and expect a change in proportion to the admitted share of passes. Per committed pass
  (`omi_conversations_v3_reconciles_total{outcome="committed"}`): reads and writes by origin
  `http:/v1/conversations-v3/reconcile` fall; `omi_conversations_v3_races_total{reason="lease_lost"}`,
  `omi_conversations_v3_model_calls_total{kind="outline"}` and
  `omi_conversations_v3_blocked_total{reason="target_deleted"}` are not higher. The outcome shares of
  `omi_conversations_v3_builder_commit_total` stay as they were. For one account, old against new is measured
  exactly by the emulator test below.
- `outline_context_on_demand` saves the background read on a miss only once every stored outline of the
  account carries `lines_key`; until its older rows are rewritten or leave the list, a miss reads the
  background as before.
- A lease lost mid-pass is found by the commit (or by the next lease-fenced write) instead of by the next
  renewal: the pass is answered `raced` as before, a little later.
- Rollback: deactivate the rule. Stored outlines keep an ignored `lines_key` field until their next rewrite.
- Old against new on a database: `tests/integration/test_conversations_v3_fewer_requests_firestore.py`
  (Firestore emulator), and `scenario compare --arms scenario/fixtures/arms/fewer_requests.json` in the
  pipeline lab.

## Per-owner holdout

An owner in the `conversations-v3-holdout` rollout cohort keeps legacy intake for NEW captures at
every stage. Use it to return specific heavy owners to legacy at `all` without a roll. Stage
admission (`conversations_v3_enabled`) ignores the holdout. New-intake sites ask
`v3_intake_held_out` after admission:

- `triggers.mark_new` (in-progress create, sync ingest, batch projection): no `recording` marker on new rows.
  A listen v3 rotation successor is the same capture continuing, so it stays v3.
- Manual cuts (`record_end`, `ends_around`): experiment-off End handling.
- Home list: legacy read mode (offset paging, `show_held`). It still shows the owner's existing
  `v3_derived` cards, and their new legacy pieces held for notes.
- `GET /v1/conversations/live`: an existing active v3 window is still served (`v3:true`).
  Without one, the answer is `v3:false`. A window lookup capped at its read limit keeps `v3:true` and
  counts `omi_fallback_total{component="feature_flags",from_mode="v3_holdout",reason="lookup_cap"}`.

Finish, episodes and the builders keep stage admission, so existing v3 recordings drain on the
v3 path and an active v3 capture can still be finished. While a legacy row is in progress beside an
older v3 window, a Finish that names a different id finishes only that named window (or its just-sealed
capture) and leaves the legacy row recording. An unnamed Finish, or a miss, runs the legacy Finish. The cohort starts empty. Add or remove
one owner per command from a private UID file (never pass a UID on the command line):

```bash
GCP_AGENT_TIER=prod-operator python backend/scripts/rollout_cohort.py --uid-file <private-file> \
  --cohort conversations-v3-holdout --project based-hardware --environment prod --add --apply
# --remove instead of --add writes an explicit false and returns the owner to normal admission.
```

Allow about 60 s for the per-process cohort cache, plus up to 120 s for the capability read cache.
The capture in flight keeps its layer; only new rows move. An unknown membership read admits as
before and counts `omi_fallback_total{component="feature_flags",from_mode="v3_holdout"}`, so a cold
cache can still admit a held-out owner. Check: once the writers have resolved membership, the owner
gets no new `recording`-marked rows. `CONVERSATIONS_V3_HOLDOUT=off` (default on) skips the check and
its read; members stay stored.

## Internal live recap beta

`CONVERSATIONS_V3_LIVE_RECAP_COHORT` controls the authenticated API detail
projection of saved live recaps and the live catch-up stream. Its default is
empty. The syntax is a comma-separated set of `uid:<uid>` entries. A missing
value, a malformed entry, a wildcard, or any percentage token closes the entire
cohort. The classic summary stream refuses rows eligible for live recap.
Finished summaries and the live Transcript tab keep their normal paths.

The released classic stream could store generated summary prose in the same
`structured.overview` field used for owner edits. Older overview-only rows
have no authoritative provenance that distinguishes the two. Denied LIVE
detail and list responses omit confirmed generated legacy sections while
retaining the ordinary editable overview and verified settled notes. The LIVE
recap surface reads only the separately attributed recap. No stored notes are
rewritten during rollout or rollback.

The Pipeline owner qualifies SCA-3062 and the Release owner applies approved
configuration through the managed deployment source for each API role serving
the conversation endpoints. Admit only the existing approved internal
TestFlight group. Keep the membership values in protected deployment
configuration and out of the public repository, issue comments, and logs.
Verify the exact serving release and build before starting the readback.
Broader release requires a server-enforced generation budget and separate
approval. The internal client cadence and telemetry do not enforce that budget.

Start with an approved member and a nonmember. Verify that the member can
retrieve a saved recap and explicitly request a live recap. Verify that the
nonmember's detail has no recap and the stream returns the typed
`live_recap_unavailable` refusal before a writer or provider call. Both must
still be able to read their transcripts and finished summaries. Use the
content-free recap events and gateway accounting receipts, described below,
to distinguish provider attempts from cache hits and lease conflicts. Exclude
deliberate first opens and retries from the automatic count. Record missing
receipts or unjoinable evidence as unknown and keep wider release closed.

Stop on the first confirmed automatic provider invocation outside an eligible
foreground Summary tab or the first window with more than one automatic
invocation for the same viewer in five rolling minutes. Use the approved
first-open-only path once it is verified serving, or disable admission by
clearing the cohort on all API roles. Record rollout or rollback with the exact
serving revision and UTC read time. Repeat the nonmember, Transcript, and
finished-summary checks on the serving revision. After a full five-minute
window on that revision, record the joined provider counts and verify that a
previously saved recap is unavailable when admission is disabled.

First filter provider-attempt timestamps to the trailing 300 seconds. Within
that window, join shared viewer aliases and deduplicate gateway attempt IDs.
Adjacent buckets intentionally overlap, so a shared alias alone cannot establish
elapsed time. Keep distinct request and foreground interval digests when grouping. Missing
or invalid diagnostics yield `join=unverified`. A `gateway_dispatch` records
intent to send. Existing gateway accounting must be enabled and healthy for
the readback interval. A `cache_hit` or `lease_conflict` with no dispatch
in that request contributes zero provider attempts. The live recap uses
transcript evidence and keeps deterministic relevance checks. It skips paid
relevance classification, task deduplication, optional account and screen
context, and pre-notes merge work. Finished notes keep the full path.

Only new `omi`/`phone` capture/sync creates become recordings. Existing documents
keep their layer through stage changes. A recording is not a product item;
`home_hidden` only removes a conversation from unfiltered Home and its count.
The derived fragment reaching an explicit manual cut is Home-visible regardless
of length or media/background classification. The normal delete, discard,
failed-summary and privacy filters still apply. A validated Finish with no speech creates a completed Home row without notes.
The persisted `manual_end` survives rebuilds and allows conversational notes
even below 20 words. Naturally ended media is hidden. Background hides only
with positive wearer recognition somewhere in the contributing recordings:
`is_user: true` or a segment-bound wearer label from authoritative speaker
evidence. Without it, background becomes conversation and uses the normal
150-word rule or the manual-end override. `kind`, `outline_kind` and the
classification reason remain available for analytics.
Finished background with uncertain recognition needs 150 words in the card itself.
Set `CONVERSATIONS_V3_UNCERTAIN_BACKGROUND_MIN_WORDS=0` (or `off`) on every service that runs the
v3 reconcile (`backend` for on-open rebuilds, `backend-sync`, `backend-sync-backfill`) to disable
the own-word floor. Validated manual finishes remain visible at every setting.
`CONVERSATIONS_V3_HOME_LIST_SHORT` (default `off`; `on` in prod for `backend`, `backend-sync`,
`backend-sync-backfill` and `backend-integration`) keeps a finished automatic
conversation under either word minimum listed on Home when it stands alone. With the default-on
`CONVERSATIONS_V3_HOME_FRAGMENT_FILTER`, an uncertain-background fragment under 20 own words stays hidden, and a
completed full card can hide an already-loaded neighbouring short. Turn that switch off to restore the prior rules
on subsequent passes. `CONVERSATIONS_V3_KEEP_SETTLED_CARDS` (default on) keeps a completed titled card that has been on Home for more
than 24 hours on Home through a rebuild. The row keeps its reason (`below_word_minimum` or
`uncertain_background_below_word_minimum`), gets the same notes as when it was hidden and owes no
conversation-created delivery. Media and recognized background stay hidden. To roll back, set the five
prod overlay entries to `off`; deleting them leaves the value on the service.
Flag-store rule `pending_audio_card` (per account, default off): while the owner has audio on the server
that is not a conversation yet, the first default Home page of the phone app starts with one unstored
`processing` / `transcribing` row, and `GET /v1/conversations/{id}` answers it for its id. Design, limits
and rollout: `backend/docs/listen_pusher_pipeline/changes/2026-12-02-home-pending-audio-card.md`.
Rollback: deactivate the rule.
A mobile capture is audio-only when the user finishes it: the transcript is produced by the
batch pipeline afterwards. The finalization worker closes such a recording through
`complete_server_batch_capture`, which stores `v3_manual_end_requested` for a `client_finalize` job.
Record admission promotes the request to `v3_manual_end` when the recording is a single batch unit,
so the window is cut and locked when its one transcript lands. A recording of several units (an
audio gap over 30 s, or over an hour) projects one unit at a time; cutting on the first would lock
a partial window, so it keeps the silence and lock timers unless the fast first transcript below
takes it. `omi_conversations_v3_batch_manual_end_total{outcome}` counts `promoted`, `fast_finish`,
`multi_unit_deferred`, `not_promoted` and `error`. Set `CONVERSATIONS_V3_BATCH_MANUAL_END=off` on
`backend` (finalization worker) and `backend-integration` (record admission) to stop both the
request and the promotion for later finishes. Stored markers remain.
`CONVERSATIONS_V3_FAST_FINISH` (default `cohort`: members of the `v3-fast-finish` rollout cohort,
added with `scripts/rollout_cohort.py --add`, no roll; `on` for every v3 owner; `off`) adds a first
transcript for a manually finished recording. When batch record admission stages the sealed audio,
`utils/conversations/v3/fast_finish.py` transcribes it once through the prerecorded provider for the
recording's language and writes the result with `update_conversation_segments`. That write marks the
recording pending and wakes reconcile, and the stored manual end cuts the window, so notes start
without waiting for the batch merge and delivery. The batch record projection later replaces the
provisional segments; once `record_projection_revision` is set the fast write is refused. Recordings
of more than 36 chunks (about 2 h 58 min) or eight units, partial records, custom STT, locked rows and
private rows are skipped. `CONVERSATIONS_V3_FAST_FINISH_CHUNKED` (default `on`) splits each unit into
chunks of at most five minutes, cut at retained-audio silences where possible and otherwise at even
offsets with a 3 s overlap, and sends them to the provider concurrently on the sixteen-worker
`fast_finish_chunk` pool: four in flight, twelve for a recording over 20 minutes. Only audio over 20
minutes makes a pass long, never its chunk count; a long pass takes its own pass slot, so it never holds
a short Finish's slot, and a short Finish waits up to 10 s for a slot instead of answering `busy`. Length,
canary and cap refusals are counted before any slot is taken. Each chunk asks the batch privacy fence
again when it actually starts, and so does the language probe right before it sends; one refusal or
error ends the pass (`privacy_blocked`), and every later check refuses without asking; a chunk is retried
once if time allows. One 45 s deadline from record admission (not the Finish tap) covers slot wait, the
Firestore reads before chunking, every retained-audio reference read (its storage timeouts capped to what
is left), both language probes, queueing and provider requests (their connect, pool, write and read
timeouts share what is left); past it the pass cancels queued chunks, waits at most 2 s more for running
ones and yields to batch as `deadline`. Language resolution (both probes) is abandoned at the deadline
as a whole, and skipped, keeping the row's language, with under 3 s left. Every Firestore call of a chunked pass (row refresh, funding,
privacy, the transcript write and the cut) is waited for only until the deadline, or 1.5 s past it after
the chunks, then abandoned as `deadline`; the write's own transaction refuses to run past that bound, and
no cut follows an abandoned write. A pass that stops early sends no further request or retry and
releases its slot when the requests in flight end. At a fixed cut the earlier chunk owns lines that start before the overlap's middle; every
later line that starts before the earlier chunk's last line ended is compared against it (words by time,
utterances by text, allowing a clipped word on either side) and keeps only what is new. Recordings over 20 minutes are a canary: `CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT`
(default 25, `long_canary` outside it) and `CONVERSATIONS_V3_FAST_FINISH_LONG_DAILY_SECONDS` (default
7200 per UTC day across the fleet, of audio actually sent, retries, overlaps and the vendor probe
included, in the Redis key `v3_fast_finish:long_audio_seconds:<UTC day>`; `long_cap` past it, and also
whenever Redis errors or takes over 1 s). A long pass reserves every chunk once plus a 30 s probe clip
at admission, and each chunk retry reserves its own seconds on the same key just before it sends; a
retry that does not fit (or meets a Redis error, a 1 s Redis stall or under 3 s of the deadline) is not
sent, and the pass yields to batch as `retry_cap`. No audio is sent unreserved, so the day cannot pass
the cap. The pass settles in the background to what it sent (unsent chunks and reserved but unsent
retries refunded); while passes run the key reads high. At 7200 about three 30-minute passes fit a day
(two while every retry was reserved up front); raising the cap is David's spend decision. Ramp
`CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT` 25 → 100 only after the first 24 h readback of long-pass
latency (first card within 60 s) and long audio seconds. Read today's total with `GET` on that key. Set `CONVERSATIONS_V3_FAST_FINISH_CHUNKED=off` on
`backend-integration` to restore one serial request per unit and the 20-minute bound. Read
`omi_conversations_v3_fast_finish_total{outcome}`, `omi_conversations_v3_fast_finish_seconds{stage}`,
`omi_conversations_v3_fast_finish_chunks`, `omi_conversations_v3_fast_finish_chunk_seconds`,
`omi_conversations_v3_fast_finish_chunk_queue_seconds`, `omi_conversations_v3_fast_finish_audio_seconds_total{path}`
(vendor probe clip included) and `omi_conversations_v3_fast_finish_wall_seconds` (written passes, from
record admission, not the Finish tap).
A manual finish that never starts the pass is counted in
`omi_conversations_v3_fast_finish_skipped_total{reason}`: `mode_off`, `already_started`, or the first
failing `fast_finish.candidate_rejection` predicate (`not_recording`, `no_manual_end`,
`status_in_progress`, `status_processing`, `status_other`, `no_private_cloud_sync`, `protection_level`,
`projection_revision`, `audio_partial`, `deleted`, `discarded`, `locked`, `custom_stt`).
Five minutes of placed-speech silence is a hard window boundary. An outline's
`resumes_previous` may undo a topic split within that interval, never rejoin
windows across the silence boundary, even with the same people. Short socket
captures and reconnects do not themselves split a continuous stretch. Listen
can seal a live v3 recording at the first 1.5 s speech pause once it is
`CONVERSATIONS_V3_ROTATION_MIN_SECONDS` old (180), or at
`CONVERSATIONS_V3_ROTATION_MAX_SECONDS` (300) without one.
`CONVERSATIONS_V3_RECORDING_ROTATION` is `off` by default; `cohort` rotates owners in
the `v3-recording-rotation` rollout cohort (`scripts/rollout_cohort.py --add`, no roll), `on`
rotates every v3 owner. Changing the env rolls backend-listen. The successor opens
first and the archive retargets late frames to it, so the sealed recording's custody
is final before it seals. A rotation-sealed recording carries
`v3_rotation_cap_seconds`; then a later recording still capturing (under
the cap) or sealed and untranscribed (up to 15 minutes) holds its stretch open.
Under `CONVERSATIONS_V3_CAPTURE_CONTINUITY`, a recording whose server seal came
within 90 s of its last line (a reconnect cut the speech; quiet seals come later)
holds the last stretch holding it, whichever device spoke last, for the next batch
recording from the same device opened within 90 s of that line. The hold lasts up to
15 minutes while that recording captures, then, if it closed in that window, up to
15 minutes after its first close (5 after the Finish request on it). It ends once it is
proven silent or batch projection stamps its latest seal landed
(`record_units_landed_seal_at`, written with the sibling completion). The
two-hour cap still bounds each resulting window. Missing transcript is not
proof of acoustic silence; qualify transcript completeness separately.

`CONVERSATIONS_V3_STRETCH_COHESION` defaults to `on`. The outline renders
stretch-local speaker labels, and short conversational topics fold within the
same silence, manual-end and two-hour cap boundaries. Home evaluates the
150-word threshold against that fresh stretch. Media, recognized background
and late fragments around published claims retain their own visibility rules.
Transcript cleanup (loop, echo, script and sync-repeat rules) changes only the card projection: it never edits
recordings, audio or stored identity. The loop, echo and script rules act only on non-owner segments. A card keeps only the
outline sections that start on its own lines.
A published card takes late speech line to line within five minutes or inside its own span. It gets at most two
notes rewrites, the second only once the words appended since the first reach max(100, 25% of the card). A null
`v3_rewrites` counts as zero.
Set the switch to `off` on v3 builder and backfill runners to restore the prior
prompt and per-topic Home minimum for subsequent passes. Existing published
windows and claims remain in place when the switch changes.

With stretch cohesion enabled, `CONVERSATIONS_V3_SILENCE_GAP_SECONDS`
controls recorded-speech grouping (120–1800 seconds), and `CONVERSATIONS_V3_LOCK_SECONDS`
controls when a card locks and owes notes (120–3600 seconds). Both default to
300. Invalid values use the defaults. When either value differs from its
default, the existing summary-open path and explicit End bypass the lock timer.
Setting both values back to 300 restores the default lock delay, still counted
from landing unless `CONVERSATIONS_V3_SETTLE_ON_LANDING=off`; disabling cohesion
restores the prior timing. Provisional rows remain reachable for the builder to finish.
A lock delay shorter than the silence threshold can finalize an initial card
while later speech still belongs to the same outline stretch. Later speech
gets its own continuation. Reconciliation can merge settled cards when the
outline and the loaded source claims cover the complete merge.

`CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP` defaults to on. A new derived window also splits
before its estimated encoded `transcript_segments` (enhanced encryption included) passes
900 KiB, below Firestore's 1,048,487-byte per-field limit. Splits use the duration cap's
continuation path; only unpublished windows split, and locked rows keep their boundaries.
The estimate over-counts ordinary speech several times, so its budget is 2 x 900 KiB, and a part also ends
before its speaker evidence, counted exactly as the speaker storage's timing fallback writes it, passes 95% of
that fallback's hard caps (or a segment id it already holds), logged as `event=v3_transcript_evidence_cap_split`. Every row is sized with the commit codec before it is
written; a stretch with a row over 768 KiB field or 900 KiB document is planned with main's 900 KiB budget
(`event=v3_transcript_size_check`), never shrinking a published row unless that row would then pass Firestore's hard
limits: an open card then loses its stored extent and outline protection and is cut by main's 900 KiB budget and its topics,
as main would (`outcome=recut`). A locked row appends late speech as
on main unless the grown row would pass Firestore's hard limits or lose speaker evidence; then it keeps the new turns
inside its own claimed audio and only the rest goes to continuation rows (`event=v3_locked_late_append`), shown on Home
as their owner is, whatever their classification (`v3_home_owner`); when only evidence overflows, speech Home would
hide as its own row stays on the visible row, each turn with its own placement where the storage's capacity rules
keep it at no cost to the row's (one real-codec check of the committed bytes; bytes past a hard limit send those
turns to visible continuations instead, never a park). A continuation never takes its owner's End; its owner is read
by id on narrow loads, and the link clears once the owner is deleted. If even that
passes a hard limit the row grows as on main and the commit parks.
Count `event=v3_transcript_size_cap_split` log lines to see splits. A commit Firestore still
rejects for size (whole document or one property) parks the owner as `document_too_large`
instead of retrying. To roll back, set `CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP=off` on builder
and backfill runners: planning, late appends and the writer are then main's, with only the commit's staged hard-limit
guard.

The cap budgets `transcript_segments` only. A finished row that predates it, a source recording
already at 1 MiB, or recording aliases can still fill a document. `CONVERSATIONS_V3_SIZE_QUARANTINE`
defaults to on. When a live pass parks on `document_too_large`,
it may set work aside in `v3_size_quarantine` on the builder lease (all or nothing, at most 64 ids):
- **Attribution.** Firestore's error must name the oversize document. A pending recording it names is set
  aside on its own, on any pass, whichever seed or open window loaded it (#27655): its own document has no room
  for another claim. Otherwise, on a one-seed pass, it must be the seed, a row the seed
  claims or feeds, or a source the commit writes for those rows. It must also lie outside everything the
  lease's open window and any unlocked seed reach through claims, time neighbours and sources: those load
  on every pass. An unnamed or unattributable rejection parks with the usual backoff.
- **Held recordings in a closure.** A held recording that a closure still loads (the open window's source, a
  co-source of a claimed row), on any builder pass including on-open, is planned from the lines its claims
  already own (`event=v3_size_held_frozen recordings= owed_lines=`). Its other speech stays in the recording,
  unwritten and owed. The commit changes only its claims, as the rows it already feeds change: never
  `v3_pending`, `v3_pending_since` or `v3_audio_purge_pending`. A held recording no claim owns is not planned.
- **The set.** Otherwise, on a one-seed pass, the set is the seed plus the pending sources the rejected commit writes for the seed's rows. Time
  siblings of unrelated rows are not set aside. The early attempt is re-armed, so the next seed runs on the
  following wake.
- **Skipping.** Seeding is the only thing that skips quarantined ids: closures still load them, so claims
  are never filtered. Seeding skips them only on a bounded pass (`CONVERSATIONS_V3_BOUNDED_PENDING` on), and
  the pass chain and the 5-minute sweep don't wake an owner whose only stale pending rows are quarantined
  under exactly that condition. A failed lease read in the sweep counts as not quarantined and wakes the owner,
  recorded as `omi_fallback_total{component="conversations_v3",to_mode="unfiltered_wake",outcome="recovered"}`.
- **Pruning.** While seeding skips held ids (the switch and bounded pending on), each size park first drops held ids that are no longer `v3_pending`
  (landed, deleted or repaired). A failed prune read keeps the list, records
  `omi_fallback_total{component="conversations_v3",from_mode="size_quarantine_prune",outcome="degraded"}` and
  still parks with the usual backoff. Otherwise nothing is read for pruning and the list is not changed. A
  closure that still doesn't fit parks with the usual backoff and records
  `omi_fallback_total{component="conversations_v3",outcome="exhausted"}` and
  `reconciles_total{outcome="size_quarantine_full"}`. Each new quarantine records `outcome="degraded"` and
  `reconciles_total{outcome="size_quarantined"}`.
- **Re-attempt.** Each id is held for 24 hours from when it was set aside (`v3_size_quarantine_at`). After
  that it is seeded again: the sweep wakes the owner, a repaired recording commits, and one still oversize
  is set aside again on that attempt with a fresh hold. An id with no timestamp is not held.
- **Readback.** The lease keeps naming quarantined rows after the park clears. Report three numbers, never
  added together: owners recovering (park cleared, the backlog outside the quarantine draining), work
  quarantined (held ids per `held_quarantine`: inside their hold and still `v3_pending`, which is what
  seeding skips; owners holding any; owners whose list is full), and owners parking without attribution
  (still parked on `document_too_large` with nothing quarantined). A repaired recording that landed leaves
  the work-quarantined count at once, though the raw list keeps naming it until the next prune.
- **Repair and rollback.** Repair the oversize document, then either wait for the hold to lapse or clear it
  as in the retry step below. Set the switch off on live builders to restore head-of-line retries; stored
  ids are then ignored.

See the [size quarantine](../listen_pusher_pipeline/changes/2026-11-26-v3-size-quarantine.md)
change note.

**[Full closed cards](../listen_pusher_pipeline/changes/2026-12-25-v3-full-card.md).** The `v3-full-cards` runtime
cohort defaults to empty (temporary: owner kodjima33, remove by 2027-01-31). A closed card whose stored transcript and
audio lists already fill the document is refused on every pass that loads it, whoever is the seed. For a member:
- **Left as stored.** The pass does not write the card and keeps its claims. It commits everything else, logs
  `event=v3_full_card outcome=left cards=N held=M` and records
  `omi_fallback_total{component="conversations_v3",from_mode="card_rewrite",to_mode="stored_card"}`. New speech outside
  the card's claimed audio gets its own card, also when it is in a recording that feeds the card.
- **Held.** An owed recording feeds the card when its new speech, or End, belongs there, or when the card still waits
  for notes after its last transcript. A line the quality guards leave off the rebuilt card is not new speech. The
  recording stays pending, and the same commit puts it on this list for 24 hours with `v3_set_aside_reason`
  `full_card`. Like a held head (Fence, below) it is loaded whole with any recording within 10 seconds of its time, so a
  second copy of the same talk never gets a card by itself. Audio inside the card's claims plays only from that card, so
  that speech stays unshown until the card is stored in parts. Speech outside the card that lands in the recording during
  the hold, or was there when a park (not a commit) listed it, appears with the next pass that loads the recording: when
  the hold lapses, a day later, or with an earlier recording of its time. Later than that while it keeps capturing.
- **Parks the owner.** When a feeding recording that does not wait yet is still capturing or shown by a card that stays
  open after the pass, when the list has no room for all of them, or with the size quarantine or
  `CONVERSATIONS_V3_HEAD_SET_ASIDE` off. A feeder that already waits goes on waiting, also while it is still capturing:
  the other recordings land, and the new speech of that recording shows with the next pass that loads it.
- **Scope.** Not on tap-to-open passes, derive or backfill, for owners whose cards can be stored in parts, or with the
  transcript size cap off. Membership is read only when a closed card does not fit, or for an owner with such a hold.
  While that read fails, the rule does not leave a card, but its holds keep their reason.
- **One recording a pass.** A parked owner loads one pending recording at a time, so the last talk can look open because
  the next recording is not loaded. The park then puts the feeder on the list with the same reason: the pass's own
  recording, or, when that is only a neighbour, every finished recording whose hold the pass refused. The next pass
  goes on. A feeder that a stored open conversation reaches is not listed while that talk may still go on: until 15
  minutes after the last word stored on it.
- **Still stuck?** The lease has `v3_blocked_reason=document_too_large` with a rising `v3_blocked_count`, and the log has
  `v3 reconcile blocked` for the owner's tag. Two causes remain. A feeder that never stops capturing and is not on
  `v3_size_quarantine`: the owner moves on when that recording ends. Or a closure too large even alone.
- **Gives way.** If a held recording does not fit in one pass with everything of its time, that park ends the hold.
  The next park or commit holds it without a reason: only its claimed lines load, and the others land. The cost is
  that another copy of its talk then gets its own card, and when the hold lapses the recording's own lines can get a
  second one. One too large for a pass even alone still parks the owner once another recording meets it, as before.
- **Add and remove.** Before adding an owner, set `v3_set_aside_reason` to `full_card` for each id on their
  `v3_size_quarantine` that has no reason, feeds a full card and is `completed`: without it the recording is loaded with
  its claimed lines only, and another copy of its talk gets its own card. Leave a recording that is itself at the limit
  without a reason. Start with one parked owner (`scripts/rollout_cohort.py`). Look at the list again a minute after
  adding them, once every process has read the new membership: an ordinary pass in between can list a recording without
  the reason. Expect that log line, a cleared park and a falling pending count.
  Removing the member restores the owner-wide park after the cache refresh. So does turning
  the transcript size cap off or storing the owner's cards in parts. Passes then read entries with the reason `full_card`
  as ordinary size holds at once, so no stored row needs a repair. With `CONVERSATIONS_V3_HEAD_SET_ASIDE` off as well
  (it is on in production), the sweep retries such an owner as if nothing were held; the cards come out the same.
- **Before going back to older code**, remove the members and delete the `full_card` values from `v3_set_aside_reason`
  on their leases. Code from before this rule does not know the reason: it loads such a recording whole and refuses the
  owner's passes until the hold lapses, up to 24 hours.
- **A failed membership read.** A size hold written while the read fails gets the reason for anyone. It lapses with the
  hold. Until the read works again the owner's other recordings can wait for one more backoff.

`CONVERSATIONS_V3_HEAD_SET_ASIDE` defaults to off. When on (and the size quarantine is filtering), the same
list also takes a pending recording whose own closure keeps tripping a closure budget (`v3_derived_budget` or
`v3_source_closure_budget`) at the head of an owner's backlog:
- **Attribution.** The pass's lane with that one pending seed overflowed the budget while it held nothing
  but the seed's closure, and the same pass's lane without a pending seed loaded nothing at all: no open
  window, no unlocked row. Beside an open window no head is named and the owner parks as before. A window that
  the self-heal sweep closed while the owner was parked no longer counts as open. Owners on
  the locked-closure allowlist are never set aside. No extra load is made.
- **Run.** `v3_blocked_head` on the builder lease holds the run (`id`, `reason`, `passes`, `since`). The head
  is due on the fifth park pinned on it for the same reason, once the first is 75 minutes old: the backoff
  ladder up to the one-hour ceiling. Another head or another reason starts a new run; parks that name no
  head leave it as it is. A run from before the recording last became pending is dropped.
- **Isolation.** On a due park the builder checks pending recordings within 10 seconds of the head's
  time. An overlap keeps the owner parked unless the entire group qualifies below. A source closure
  budget requires isolation by default. A head whose time cannot be checked (still
  recording, unreadable, more than 32 other pending recordings from 12 hours before it to its end, a
  failed read) counts `outcome="unproven"`.
- **Derived budget groups.** For `v3_derived_budget`, all overlaps must be unclaimed, completed and inside
  the head's speech span. Each source must be readable, pending and unchanged for at least 75 minutes,
  past any settlement wait by that much, with no outstanding batch transcript. A truncated page,
  unreadable nonterminal peer, competing hold or insufficient room blocks the group. The lease transaction
  rechecks each member's revision and pending bit in one masked BatchGet of at most 32 documents. A late
  write invalidates the entire group. The builder never extends an active peer hold. On success the
  next pass can reach unrelated recordings while every group member remains pending.
- **[Extended budget groups](../listen_pusher_pipeline/changes/2026-12-23-v3-budget-overlap.md).**
  The `v3-budget-groups` runtime cohort defaults to empty. On due budget parks, the builder uses the
  existing membership cache (one point read on a cold miss). Unknown membership leaves the default
  check in place. Start with one QA owner using `scripts/rollout_cohort.py`.
  For either budget the same ascending pending query can look up to 12 hours past the original
  right boundary, still reading at most 34 documents. Each overlap can extend the end.
  Stop at the first start more than 10 seconds beyond that end. An overlap starting before the
  head, a group reaching beyond the query, or an overflow document within the group leaves the
  owner parked. The same stability, no-peer-claims and transaction checks apply to every member.
  Check for one card for the later independent source and unchanged pending bits for the group.
  Remove membership to stop new extended holds after the cache refresh. Existing holds expire within 24 hours. Turning
  `CONVERSATIONS_V3_HEAD_SET_ASIDE` off also stops skipping all held heads immediately.
- **Fence while held.** A load that reads any recording within 10 seconds of a held head's time, as a
  seed or through a closure, placed or owed, loads the head too. If that load overflows, the park names no
  head, ends the head's hold and counts `outcome="pulled_back"`. `v3_set_aside_reason` then reads
  `pulled_back` for that head: it is seeded first again, the owner parks on it as before the change, and
  it is not set aside again while it stays owed. The time check cannot see a placed neighbour, so without
  this the head would be set aside and pulled back once a day. Its entry in `v3_size_quarantine_at` is
  then the pull time, not a hold. It leaves the list on the next park after it lands, or after it became
  pending again later than the pull (a new obligation). A marked head keeps a place on the list of 64
  but takes none of the 32 head places.
- **Hold.** The head joins `v3_size_quarantine` with a 24 hour hold and `v3_set_aside_reason` records why.
  It stays `v3_pending`. After the hold it is seeded again and stays listed, unheld; if it overflows the
  same way it is set aside on that attempt. Heads take at most 32 of the 64 slots. The skips and the
  pruning are the size quarantine's.
- **Deleted target.** A `target_deleted` park is set aside the same way when every tombstoned id it met is a card this
  plan would make. All pending recordings that say something in the minutes of the earliest refused conversation (or
  of one that shares a recording with it) are held together, one head slot each, also when other words of theirs are
  on a card. All or none: one that is still going on, is unreadable or was edited in the last 75 minutes leaves the
  owner parked. Everything else is planned without them. Held recordings stay pending. The allowlist does not apply,
  nor does `pulled_back`. A later recording that speaks in the same minutes is refused by itself and joins them after
  five parks over 75 minutes. A set-aside clears the backoff so the next seed runs on the post-park wake.
- **Refused conversations.** Each `target_deleted` park writes `v3_refused_talks` on the builder lease: per deleted
  conversation its minutes, the first refusal and the pending recordings that speak in them, at most 64 ids, beyond
  which the entries refused longest ago go. The minutes start with the refused card and end where the deletion marker
  says the conversation ended (markers written since Dec 27 2026), else with the refused card, at the latest when it
  was deleted; they do not change later. A deletion marker stops one id, and the same words planned with another first
  line have another id. So a commit is also refused when a card under any other id would newly take what any recording
  says in those minutes, for as long as the marker stands and one of the listed recordings waits. Words that
  `deleted_spans` cover do not count, nor do minutes the card already has. Speech at other times is planned as usual.
  Entries exist from the first refusal after this deploy on.
- **Deleted minutes.** A load also reads `deleted_conversations` by `created_at`, from twelve hours before the first
  waiting line that is on no card yet to the last one: one query per pass, none when nothing new waits, a further page
  only when more was deleted there. A card that the builder made (`v3_derived`, or its id is the one of that start) counts.
  Markers name its end (`finished_at`) since Dec 27 2026. A waiting recording that says anything in those minutes, or
  starts to speak up to ten seconds before them, is refused and set aside like above, from the first pass on, whichever
  recording the conversation came from. One that is still going on is planned without those lines and is refused when it
  ends; its card does not claim them, so a link to that card shows the words without the notes. One that waits for
  nothing is planned without them too. A held recording is planned with its claimed lines only. A marker without an end, or of a manual merge, counts only for recordings that start to speak within ten seconds
  of its start. A recording whose `deleted_spans` name that conversation counts only inside its minutes.
- **Long waits.** A deleted conversation refused again two days or more after its first refusal counts its waiting
  recordings once a day in `omi_conversations_v3_deleted_talk_waits_total{sound}`, and one warning line
  `event=v3_deleted_talk_waits` gives the number of recordings, the days and `sound_days_left`. `sound` is `kept` when
  the recording has its stored audio files, else the time until the uploaded file is 14 days old and the bucket deletes
  it. `under_3_days` needs somebody the same day: after that date the sound of the other speech in it is gone, and only
  its words stay. Never release such a recording by hand; a complete deletion mark on it does.
- **Indirect size failures.** If direct quarantine cannot attribute a named oversized derived
  document, the builder checks whether the only pending seed loaded that document through
  stored claims, sources or time neighbours. All loaded rows must be complete and readable,
  without deleted spans, independent roots or held sources. After the same five parks over
  75 minutes the bounded peer check must prove isolation. The head stays pending, uses the
  time fence and does not receive the direct size quarantine alert. The blocked reason stays
  `document_too_large`. Count these decisions under `reason="oversize_dependency"` on the
  set-aside counter. See the [change note](../listen_pusher_pipeline/changes/2026-12-22-v3-oversize-dependency.md).
- **Never set aside:** `account_deletion`, `target_exists`, and a `target_deleted` park that names no head
  (a stored row or a patched neighbour).
- **Readback.** `omi_conversations_v3_set_aside_total{reason,outcome}` (`set_aside`, `full`, `overlap`,
  `unproven` or `pulled_back`, one count per park; `reason="source_deleted"` is not a park and counts each
  recording its owner deleted while a pass was placing it) and
  `omi_fallback_total{component="conversations_v3",to_mode="head_set_aside"}`. `set_aside` without a
  `pulled_back` soon after is a release that held. An owner still parked on a budget whose
  `v3_blocked_head` does not advance holds an open window or an unlocked row, or is on the allowlist. One
  whose run is past five parks with nothing set aside has a head marked `pulled_back`, or one counted as
  `overlap` or `unproven`.
- **A deleted recording.** A bare marker blocks new use but does not establish who requested deletion. Check the
  original request, merge lineage, pending erasure work and holds before treating a marker as mistaken. If evidence
  is missing, keep it blocked. Never remove a marker to resolve a builder retry.
  Only after explicit approval, recheck those conditions and the exact marker and recording revisions in a transaction.
  Remove the erroneous marker and any `v3_owner_deleted` flag together and set `v3_pending` to true and
  `v3_pending_since` to server time for a live recording. A legacy source stays on its backfill path.
  If the queue fields would exceed the document limit, stop before writing and arrange headroom first.
  Read back the flags and check the next pass. This does not recover anything already erased.
- **Rollback.** Set the switch off on live builders: ids named in `v3_set_aside_reason` stop being skipped
  at once and leave the list on the next size park. Size quarantine ids are unaffected.

See the [head set-aside](../listen_pusher_pipeline/changes/2026-12-07-v3-head-set-aside.md) change note.

`CONVERSATIONS_V3_MAX_WINDOW_SECONDS` defaults to 10800 (three hours).
The first transcript line whose recorded start reaches the limit starts a new
stretch. The earlier live stretch locks and enters normal processing, and the
successor owns the live row. This boundary applies with either cohesion setting
and in historical planning. Values from 120 to 10800 set a shorter or equal
limit. Invalid values use 10800. To roll back, set
`CONVERSATIONS_V3_MAX_WINDOW_SECONDS=0` on builder and backfill runners
(`off` is also accepted). Stored windows and claims retain their existing
ownership. Track `omi_conversations_v3_window_cap_cuts_total` and verify that
live windows stay within three hours plus the configured lock delay.

A silence gap above 300 seconds also switches on sit-down cutting:
- The outline sees pauses of 2 minutes or more as `---- N min without speech ----`
  marker lines. A sit-down rule replaces the hard-boundary sentence.
- Neighbouring `conversation` entries of one stretch join into one card, with
  topics as sections. They stay apart when both name people and share none.
  Dictation under the Home word minimum between two of them joins as a section.
  Media, background, longer dictation and manual-end stretches keep their own
  cards.
- Each card meets the Home word minimum on its own words, not the stretch's.

Setting the gap back to 300 seconds turns sit-down cutting off for later passes.

At any timing, a stretch over two hours is cut at the last line that starts
within two hours of its start, then again from there. The cut ignores the
outline and does not move as live speech arrives, so a locked part never
strands lines between an old and a new cut. One ownership rule
(`planner.Ownership`) serves both the cap and the projection: a row that
published the exact segment from that recording owns it (open rows included);
only when no row does, containment in a row's window and audio claim decides,
locked rows first, so a revised turn stays with its row. When a locked row owns
the first line of a part, the part ends at the first line it does not own, so
rows cut by earlier code or an earlier pass keep their cut (even when a turn
straddles it or a held turn is revised) and the cap counts from there. A locked
row that owns none of the stretch's lines never cuts it.

With stretch cohesion on, live passes count the lock delay
from the later of the stretch's last speech and when that speech landed
(`v3_speech_landed_at`, written in the same transaction as the speech by the
live transcript write and sync assignment, and only when the speech changed). A
batch of old speech from
offline sync then waits the lock delay after landing instead of locking on
arrival. For owners on `CONVERSATIONS_V3_SETTLE_OLDER_OWNERS` (owner tags or `*`; empty by
default, so every pass is main's) that holds for an older stretch of device-sync files too: only the newest stretch
may stay open, so when one device's synced old speech lands behind newer speech from that
device, no transcribed audio covers the silence gap after it and nothing has placed it yet,
live passes leave it out and keep its recordings pending until the lock delay after
its last landing. Live, batch and rotation captures, and synced speech behind only another
device's speech, keep their schedule. The deadline is stored on the recordings
(`v3_settle_until`), so the wait holds after the newer conversation locks and leaves the
loaded page; the pass chain does not count those held recordings as owed work. When the
pending page is full, the loader also looks for a held file's off-page pending siblings of the
same device by capture time (metadata only, at most 32 documents per pass); one it finds holds
the stretch until both share a page, up to 15 minutes past the deadline, and a lookup that cannot
finish or fails holds nothing. A `settlement_deadline` task wakes the builder at each held deadline (and each minute
past one while a sibling is missing) and is retried while the builder lease is busy; a wake that
cannot be created keeps the pass chain going until a later pass creates it. `omi_conversations_v3_settle_older_total` counts passes that hold an
older stretch. Custom timing (either setting differs from 300) always uses this clock.
At the default timing, `CONVERSATIONS_V3_SETTLE_ON_LANDING` (default on) selects it;
set it to `off` to count from the last speech again. At any timing, `off` also turns the
older-stretch settlement off (no hold, no settlement wake, `has_pending` is main's). Backfill and re-derive keep the
recorded clock.

The recording-speaker picker for a derived conversation reads and edits only
that copied window. Shared source scopes cannot expand it into other product
conversations. Legacy recording-wide naming keeps its existing behavior.
Search and agent reads retain short and hidden conversations. The exact reader
classification is `../conversations-v3-readers.json`; run
`python backend/scripts/check_conversation_readers.py --inventory` for every site.
Pipeline, sync, audio, custody, retention, export, deletion and builder readers
are explicit exceptions. Raw product by-id readers use a recording guard because
they do not all pass through the conversations router. Typesense's external
extension may still index recordings; first-party projection deletes them and
hydration rejects them. Admin raw-index counts may therefore be inflated.

Deterministic reconcile conflicts (`target_exists`, `target_deleted`, `multiple_open_conversations`,
the closure/derived budgets, `recording_decode_unavailable`, `account_deletion`, and
`document_too_large` when a written document exceeds Firestore's 1 MiB limit) answer the task with
outcome `blocked` instead of a 500 retry and park the owner on the builder lease doc
(`v3_backoff_until`, 5 min doubling to 1 h, token-fenced); `v3_pending` stays owed, on-open bypasses it,
backfill never parks the live builder, and the next successful commit clears it. `request_too_large`
is a commit request over Firestore's payload limit. Blocked and backoff live passes still drain notes for
windows earlier passes committed (not for `account_deletion`). A pass fenced by a completed account wipe ends
without a park or successor task; a pending wipe still parks, so a restored account resumes. The blocked log carries `owner=<sha256[:12]>`
and the redacted cause. A size failure also logs `v3 projection write too large
kind=<derived_row|recording|builder_lease> bytes=<estimate> claims=<n>` for the largest staged document.
Batches split at 2 MiB of derived rows or 8 MiB of all writes, counting each source claim rewrite. Source `claims` are deduplicated on every
commit: the 2026-11-18 incident was a fresh late-speech window time-matching a retained finished id, so
two planned rows re-added the same held claims and the array doubled each pass. A planned id that
already exists outside the loaded closure is adopted as the prior (live derived rows only). Adoption repeats
for ids no earlier round read, at most three rounds per plan and only while a round adopts something; a refused
or still unadopted id parks the owner.
In `omi_conversations_v3_deliveries_total`, `writes="lease_only"` means lease claim, renewal and release only;
backoff or cursor state stored on the lease document is `work`.
Watch `omi_conversations_v3_blocked_total{reason,stopped}` and `omi_conversations_v3_adopted_total`; an owner
blocked for hours needs investigation. An owner whose builder has committed nothing for a day parks about once an hour
with `stopped="over_a_day"`, so this is about how many owners stand still, by reason:
`sum by (reason) (increase(omi_conversations_v3_blocked_total{stopped="over_a_day"}[24h])) / 24`. This is a lower
estimate: an app open that commits starts the day again, and one that is refused delays the hourly retry. An owner who no
longer records counts too while an old recording waits. See the
[change note](../listen_pusher_pipeline/changes/2026-12-25-v3-stopped-people-count.md). With `CONVERSATIONS_V3_BOUNDED_PENDING` on, a legacy
closure-budget or document-size park gets an early background attempt. A closure-budget park
starts with eight seeds and can fall back to one. A document-size park starts with one seed.

For recent unplaced speech, check `sum by (reason) (increase(omi_conversations_v3_recent_speech_blocked_total[75m]))`.
The alert fires above zero for five minutes. This counts background park events, including retries.
Failed loads and bounded pages can hide newer rows. Compare `omi_conversations_v3_park_decisions_total`
by decision and rejected kind with the [last lease observation](../listen_pusher_pipeline/changes/2026-12-26-v3-background-park-evidence.md).

The final commit remembers a successful smaller page on the builder lease. Before loading
the projection, the builder can clear discarded or deleted markers within the oldest 50
pending rows under that lease. A pass loads owner-wide unlocked windows one page at a time and,
while windows remain unvisited, wakes itself a minute later with a task named by its lease token.
A derived-budget park recorded before paging shipped, with indexed unlocked windows and no
`v3_unlocked_paging_attempted` yet, gets one more early attempt that sets it; a new park sets it
when it is recorded and waits out the usual backoff. See the [bounded pending](../listen_pusher_pipeline/changes/2026-11-26-v3-bounded-pending.md)
and [bounded unlocked](../listen_pusher_pipeline/changes/2026-11-26-v3-bounded-unlocked.md) change notes.
A one-seed closure still over the derived budget (one long recording owning hundreds of locked
one-line windows) parks with `v3_bounded_pending_attempted` already set. The owner list
`CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS` is bound on every loader from its Secret Manager secret, pinned to
one version (`deploy/runtime_env/prod.overlay.yaml`). Version 1 is `none` and admits nobody; version 2 admits
the first measured owner (#27655); version 3 is version 2 plus one watch-high parked owner (David 2026-12-15,
SCA-9095); version 4 is version 3 plus Support's parked account (Chief of Staff 2026-12-15 after #28497 24h
clean check; paired with `CONVERSATIONS_V3_LOCKED_DAILY_PASSES` `'40'` on all four loaders). Rollback from
version 4 / `'40'`: pin `version: '3'` and `CONVERSATIONS_V3_LOCKED_DAILY_PASSES` `'20'`. Owner tags never go in Git (this repository is public), so the list reaches
the loaders only through Secret Manager. Rollback: pin version 1 and roll the four loaders.

**Before the first owner (done 2026-12-10, #27910; kept for a rebuild).** This step needs an operator with Secret Manager and
IAM rights in `based-hardware`; Release's `ro-prod` identity cannot verify or create secrets or grants.
1. The operator creates the secret `CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS` with version 1 payload `none`
   (it admits nobody) and grants `roles/secretmanager.secretAccessor` on that secret to
   `backend-runtime@based-hardware.iam.gserviceaccount.com`. They post the secret metadata and the grant on
   SCA-2918, never the value.
2. Only then, a small PR binds it on the four loaders in `deploy/runtime_env/prod.overlay.yaml`
   (`secrets:` entry `CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS`, `secret` of the same name; the pump inherits
   it from integration), adds `v3-locked-closure-owners` to the activation manifest over the same four
   runtimes, and adds the binding to the approved secret-binding baseline. A binding to a secret that does
   not exist stops the next revision of all four services from starting, so this PR merges only after
   step 1's receipt.
3. Roll the four loaders. Record the secret version their serving revisions read. The binding pins a
   version number on all four (the activation manifest checks they are equal), never `latest`.

**To admit an owner.**
1. Take the owner's `owner=` tag from the `v3 reconcile blocked reason=v3_derived_budget` log line.
2. The operator adds a new version of the secret whose payload is the full comma-separated tag list.
   Never put a tag in Git or in an env edit. A PR pins that version number on the four loaders (and the
   approved secret-binding baseline).
3. Roll a new revision of every runtime that runs `store.load()`: `backend` and `backend-integration`
   (the on-open builder), and `backend-sync` and `backend-sync-backfill` (builder tasks; the task handler
   can target either). `pusher` and `backend-listen` only mark pending and enqueue; they never load a
   closure. A loader still on an old revision keeps parking the owner until it rolls.
4. Clear the park as below.

The next pass loads the locked claimants within the allowance and commits in at most
`CONVERSATIONS_V3_LOCKED_MAX_BATCHES` batches. That is about 6.5k to 30k reads per pass. A pass whose
commit would need more batches writes nothing, uploads no transcript to the object lake (the cap is decided
before preparation can offload), and retries down the same ladder a load-time overflow
uses, pending and unlocked seeds alike: 32 pending + 8 unlocked, then 8 + 8, then 1 + 1, then one seed of
either kind. The step comes from the seeds the pass read, so it re-enters at most three times, and it parks
only at one seed. Only builder passes get the allowance: derive and re-derive keep their partition bounds,
so a heavy derive is planned as its own run.

**Per-owner daily budget.** While pending remains, a pending-seeded request can run up to 3 inline passes,
and the owner is woken again each minute, so the budget counts attempts. Every builder load of a listed
owner charges one attempt to `v3_locked_day` / `v3_locked_passes` on the builder lease, in its own
transaction under the held lease, before the load reads anything. That covers a capped attempt and each
smaller-page retry, a commit interrupted after a committed prefix, a smaller page that fits the origin
bound, and a parked pass. `CONVERSATIONS_V3_LOCKED_DAILY_PASSES` (default 20; production sets 40) is the day's budget. A
spent day, a lease that is not held, or a charge that cannot be written loads with the origin bound, so
the owner parks as before.

The ceiling is attempts x the most one attempt can read:
- the charge: 1 read and 1 write, at most three tries;
- the load: at most about 5.9k reads. It admits at most 6 x (449 - sources) rows (2,694 with no sources), what
  six batches can commit, and fetches at most twice that many derived documents plus one sentinel (5,389),
  repeats included:
  a row that a claim read and a time query both return, or that spans several interval queries, counts each
  time. Add up to 400 sources and the seeds. An on-open load's seeds are the open window's recording ids, which the
  planner appends uncapped: an allowance load reads at most 400 of them, each once, and parks on
  `v3_source_closure_budget` before reading any when there are more (main reads every entry before that same park);
- the commit: up to about 24k reads, and each batch runs its body at most three times, whatever restarts it
  (main's contention retry, or a cold transcript pointer). The commit loads each batch's pointers from the lake
  before its transaction, so pointers never replay the body; a fourth run parks before it reads. So up to about
  72k (3 x 24k). The preload and the three-run cap apply to every listed owner's builder commit that has pointer
  rows, inside the origin bound too: every such load is charged. A commit inside the origin bound keeps main's
  batches (the batch cap and the row clamp apply only past it), so it reads what main's pass of the same closure
  reads, with at most three runs per batch instead of main's replays. An inline-only commit inside the bound is
  main's path unchanged;
- the load's own lake reads: decoding a fetched row or source whose transcript is a lake pointer costs about one
  object GET, repeats included, because the decoded memo holds only 32 entries. At most 5,388 decoded derived
  documents (the sentinel is never decoded), 400 sources and the open window: about 5.8k GETs;
- the pointer preload: at most 32 lake object reads per batch (192 per attempt past the origin bound; inside it, one
  per pointer row committed, which main's transaction loads anyway), and no Firestore reads;
- renewals: a few reads.

That is about 78k Firestore reads and about 6k lake object GETs per attempt past the origin bound. Per listed owner per day, the ceiling
is **about 1.6M Firestore reads (20 x 78k) and about 0.12M lake GETs (20 x 6k)**. The lake term is zero while the
closure's rows are inline, which is every row in prod today: prod admits no lake writes (`OBJECT_LAKE_WRITE_ENABLED`
false, and the prod stage is not a lake write stage). If lake writes are ever admitted, each offloaded row's upload
also runs the upload-candidate protocol (owner-fence reads and candidate transactions, reuse included); restate
this ceiling before that rollout. Measured attempts read 6.5k to 22k, so a typical day is well under it. A listed owner can spend its daily
budget (40 attempts in production, code default 20) early in the UTC day and then runs at the origin bound, parking as before, until 00:00Z resets the
day: in the readback, a `v3_locked_passes` at the configured cap (40 in prod; 20 default) with pending still owed is that case, not a regression. The
readback reports both terms: Firestore reads per attempt, and lake object GETs on the lake bucket (Cloud Monitoring
`storage.googleapis.com/api/request_count`, method `ReadObject`, an aggregate read with `ro-prod`). Parked retries after the
budget is spent run at the origin bound, as for any parked owner today. Admit owners one at a time first. A
step expected to exceed 10M reads a day (more than about six listed owners) needs the Firestore cost owner
(SCA-2173).

**Production is set to 16 batches and 40 daily passes** (16 batches since 2026-12-13; 40 passes since 2026-12-15, all four loaders), so that a closure whose stored speech splits into more
than six batches can be saved. The figures above are the code default's, 6 batches / 20 passes. At 16 batches:
- rows: the allowance is the bound (1,024 + 2,048 = 3,072), not 16 x 449;
- load: at most 2 x 3,072 + 1 derived documents and 400 sources, about 6.5k reads;
- commit: each batch reads the closure again, 16 x (3,072 + 2), and looks its own rows up among the deleted
  conversations, 3,072 in all. That is about 52k, three times at most, plus one read back of the stored rows (3,072):
  about 160k;
- an attempt: about 166k (204k if all 16 x 449 = 7,184 slots held new conversations looked up among the stored ones).
  At production's **40 attempts** (code default 20 would be 3.3M / 4.1M): worst-case **about 6.6M Firestore reads per listed
  owner per day** (8.2M if every slot were new, 9.2M worst-day bound in `tests/unit/test_conversations_v3_locked_save.py`,
  which keeps one owner's production values under 10M). By comparison, `#28497` 24h readback observed ~66k reads/day
  on the first owner (now drained to 0 pending);
- lake GETs: about 7k per attempt and 0.28M per day at 40 attempts (0.14M at 20), still zero while rows are inline.

Version 4 lists 3 owners (first already drained, SCA-9095, and Support's parked account), approved by Chief of Staff 2026-12-15 under the existing stop gates; further expansion needs the Firestore cost owner (SCA-2173).

A 16-batch save is 16 transactions. It can stop between two of them (instance gone, lease lost). What is stored by then
is whole conversations with their claims, and every recording stays owed until the last batch, so the next pass finishes
without a duplicate. **Way back:** setting the limit to 6 again is safe at any moment, halfway included: the commit counts the
whole closure's batches before its first transaction, so it parks and writes nothing, as it did before, and
raising the limit again resumes. `tests/integration/test_conversations_v3_locked_save_interrupted_firestore.py` runs each
case. The builder holds its lease for the whole save, so another pass of the owner answers `busy` meanwhile. Opening a
conversation the builder still owes starts an on-open pass under the same limit; the summary stream waits for it
8 seconds at most, as for any owner, then serves the stored row.

The row clamp is an upper bound from sources and the lease only: removals, absorption redirects (up to 16 writes),
retire, retired and settle writes, and the byte and pointer splits on prepared rows are not known at load
time. A closure that needs more batches for those reasons still parks at the commit's batch cap
(`LockedBatchCap`, before any transaction), which stays the backstop.
Each attempt is charged to the pass's own builder lease token: a stale pass, whose token no longer holds the
lease, charges nothing and loads with the origin bound.

Kill switches: an empty list, or `CONVERSATIONS_V3_LOCKED_DERIVED_ALLOWANCE`, `_DERIVED_BYTES`, `_MAX_BATCHES` or
`_DAILY_PASSES` (each `CONVERSATIONS_V3_LOCKED_*`) set to `0`, restores the origin bound for every owner; a
negative or unparseable value keeps the default.

An owner that still parks needs the fragment repair (SCA-2918). To undo, add a secret version without the tag (or `none`) and roll the four loaders.
`CONVERSATIONS_V3_COMMIT_LEASE_RENEWAL=off` stops the lease renewal before each later projection batch.
A renewal that fails mid-commit leaves the batches already written: a committed prefix, as any multi-batch
commit can today. Pending stays owed, and the next pass completes the closure.
See the [locked-closure allowance change note](../listen_pusher_pipeline/changes/2026-11-26-v3-locked-closure-allowance.md).

A new failed bounded pass records `v3_bounded_pending_attempted` (and, with unlocked windows,
`v3_unlocked_paging_attempted`) on the builder lease and observes the usual backoff. An operator
clears the park by deleting `v3_blocked_count`, `v3_blocked_since`, `v3_blocked_reason`, `v3_backoff_until`,
`v3_bounded_pending_attempted` and `v3_unlocked_paging_attempted` on
`users/{uid}/conversation_v3_leases/builder`. After repairing a size-quarantined recording, retry it at once
by also deleting `v3_size_quarantine` and `v3_size_quarantine_at` on that lease (or only the repaired ids
from both).

Each source has a durable `v3_pending` obligation. Tasks use the dedicated `conversations-v3`
Cloud Tasks queue and the configured sync origin/OIDC identity unless
`CONVERSATIONS_V3_TASKS_QUEUE` / `CONVERSATIONS_V3_TASKS_URL` override them. A named
task coalesces each owner-minute. Explicit manual ends use a separate,
deterministic source-close task name so an already completed live task in the
same minute cannot swallow the close. They do not wait for the silence deadline.
Automatic end detection still waits five minutes of speech quiet; this is not
a measured 30-second end-to-notes guarantee. The scoped live recap can run before that background close wait for admitted testers.
Finished Standard notes use the existing summary stream.
The builder holds a Firestore token/expiry
lease, revision-checks sources and targets, and writes conversation copies and
recording claims together. A conflict retains pending work. Declare indexes
with `generate_firestore_indexes.py --write`; schema readiness is an operator
gate before admission. Pending intake retains the oldest 32 obligations without a fixed 20-minute
anchor; capture-time continuation uses a bounded lookahead of at most 33 rows
(including equal timestamps). An undecodable/absent transcript cannot block the
rest of the owner: unreadable recording markers settle without a new window;
transient pointer-fetch/infrastructure errors retain their retry.
The builder and request summary share conversation leases. Renewal retries
transient faults three times and stops renewing after 15 minutes; token/expiry
fences still reject late writes. On-open's eight-second timeout shields the
tracked reconcile; a running outline retains its lease until the worker exits.
Reconcile errors log only exception class and stream the stored row. A supplied
summary token is released even on a fresh/ineligible stream exit.

Cached outlines are encrypted; transcript copies use the existing storage codec.
Finished-window copies retain user edits and stable titles. Recordings never
enter model processing, apps, memories or webhooks. Automatically ended short speech of at least 20
words uses the existing task extraction rules and memory processing without a
summary call. Media/background have no derived processing. Summaries reuse the
existing notes prompt; the v3 background lane and the on-open lane are both
Luna/low on the Standard tier (the background lane left the gateway's Flex-first
list on 2026-11-24; `LLM_GATEWAY_FLEX_FIRST_LANES` can name it again). Metering
stays in the gateway and usage tracker. The section stream uses the chat `data:` / base64 `done:` /
JSON `error:` protocol and stores only a complete revision-fenced result.
Terminal processing/outline retry exhaustion and affirmative transcription
failure show tile_state:failed, status:completed and summary_retryable when
copied speech can be retried. Locked presentation is retained. Partial/unproven
capture alone stays transcribing. Explicit reprocess owns the copied window,
resets the retry budget, bypasses short/covered-summary reuse and writes
writing -> done/failed; its notes use Standard. Home feed follows home_hidden
for v3, including failed rows, while retaining deleted/discarded/recording guards.

For recording-piece conversations, `/urls` and plugin backup return only the
conversation-level dense MP3 or pending, never covering per-file playback URLs.
The builder trims on each recording file's clock, subtracts deleted spans and
collapses gaps; spans use the copied transcript's conversation-relative clock.
Source metadata, pieces and effective deletions fingerprint the immutable blob.
Pending/unavailable /urls returns per-alias status entries without URLs so
released playback/export polls continue honestly; cached playback stays dense.
Permanent unavailable fingerprints stop re-enqueue until pieces/source change.
Temporary missing metadata/chunks/short PCM never export a partial artifact;
bounded task retries and the existing failed-merge recovery path retry them.
The v2 artifact format invalidates any older partial cache. Trim and wall spans
use normalized playback_start when present, retaining raw chunk keys for I/O.
Individual alias downloads redirect to that artifact or return 202. The manifest
retains file-local windows and skips missing/not-ready pieces. Public shares
expose only copied transcript windows. Claim release follows durable deletion
intent; settlement re-arms purge for unclaimed completed sources. Reclaim closes
the recording before physical deletion; failed erases remain owed.

Metrics: episode calls by route template, X-App-Build bucket (pre_v3/v3_capable/unknown), app channel and
v3; episode compose attempts by v3; daily active pendant owners with latest
legacy capture; builder outcomes, pending age, first speech to visible, end to
summary, first/rewrite writes and model calls. The builder's
omi_conversations_v3_uncertain_recognition_shown_total counts committed exposure
transitions caused by uncertain recognition (no owner labels). Gateway usage supplies actual cost
and per-owner accounting; aggregate Prometheus labels never contain owner IDs.
omi_conversations_v3_terminal_failures_total counts committed transitions with
static reason labels: outline/transcription/attempts_exhausted/processing.
Layer counts aggregate the unfiltered recording/Home-hidden layers without
optional-predicate composite indexes. Rare filtered layer counts select at most
10,001 metadata rows per layer, fail 503 above 10,000, and apply predicates locally; no
transcript decoding. The generated manifest has 304 composite indexes.
The daily gauge refuses a truncated scan rather than publishing a partial count.

## Recovery sweep

Cloud Scheduler calls `POST /v1/conversations-v3/sweep` every five minutes with a 600 s
attempt deadline. Client setup has 15 s, stale owners 240 s, owed summaries 90 s, audio
purges 60 s, transcript parts 45 s, memory 75 s and planned backfills 30 s. This leaves
45 s for request overhead. A phase timeout stops further dispatch from that phase.
An in-flight executor call can still finish under its own RPC deadline.

Watch `omi_conversations_v3_sweep_steps_total{phase,outcome}` across consecutive runs.

- `finished` counts a phase that returned. `deferred` also increments when stale work
  reaches 210 s and saves a cursor. The next run resumes after that row, including
  timestamp ties. A completed scan clears the cursor. If the cursor expires after an
  hour or Redis cannot read it, discovery starts at the head. Check Redis and queue
  latency if deferrals persist alongside increasing pending age.
- `failed` counts a failed wake, unreadable row, scan, cursor write or phase timeout.
  `stopped` records three consecutive failed wakes. Later phases still run and
  `SweepIncomplete` produces HTTP 500. A clean deferral alone allows HTTP 200.
  A failed purge retains its own pending marker, attempt count and five-minute retry.
- `paused` counts a run that skipped `audio_purges` because `CONVERSATIONS_V3_AUDIO_PURGE_PAUSED`
  is on, its default. `v3_audio_purge_pending` stays set, holds are untouched and
  `omi_conversations_v3_audio_purges_total{outcome="erased"}` stops growing. The same switch makes
  a conversation delete leave an upload original that names other conversations in its
  `conversation_ids`; that list and the deletion tombstone say what is owed. Account erasure and
  operator erasures ignore the switch. To resume, set it to `false` on backend, backend-sync and
  backend-integration. The next sweep runs every owed purge. Shared originals do not resume by themselves.

After rollout, check 24 hours of backend-sync request logs for HTTP 200 under 600 s,
zero 504s and zero sweep 500s. Check for recurring `stale_owners` failures, especially
`DeadlineExceeded`, and new events in Error Reporting group `CKTKn-H83678wQE`.
See the [budget change](../listen_pusher_pipeline/changes/2026-12-25-v3-sweep-budget.md)
and [failure handling](../listen_pusher_pipeline/changes/2026-12-23-v3-sweep-failures.md).

## Sync redirect custody repair

Sync redirects transfer transcript-only claims and card source links in the same transaction
as the donor redirect. When playback backing, deletion spans, competing claims, or missing
speech evidence prevent a transfer, sync keeps the original source. The transfer checks every
line in the proposed claim against the published card and preserves the card's existing fields.

For an already-published chain, use the explicit custody repair in coordination with the live
re-derive owner. Keep overlapping repairs on the same owner paused during qualification.
Run the preview with the read-only operator profile and keep the resulting card IDs, claim
ranges and receipt in the approved QA channel.

```bash
PYTHONPATH=backend backend/.venv/bin/python -m scripts.conversations_v3_sync_custody preview \
  --uid "$QA_UID" --donor "$DONOR_ID"
```

A `ready` preview lists the original and proposed claims and card links. A `skipped` preview
reports the first reason the chain needs review. For example, playback references need proof
of equivalent backing, and competing claims need evidence beyond overlapping clocks.
The operation moves custody for supported cards. Existing Home visibility, titles, transcripts,
notes, and audio references are preserved.

After separate approval, use `apply --uid "$QA_UID" --donor "$DONOR_ID" --receipt "$RECEIPT"`
with the same module and scope. The receipt binds the exact project, owner, redirect path, edits,
and Firestore revisions. Apply updates all affected documents and creates the rollback journal in
one transaction. Repeating apply with the same receipt reports the recorded outcome.
Use `rollback` with the same arguments to restore the prior fields. Rollback refuses when a source
or card has advanced, acquired a tombstone, or changed lineage. Re-preview and escalate those cases.
Successful rollback consumes that receipt.

Each attempt reads at most nine source documents, 64 claimant cards, their tombstone documents,
the account deletion marker and the journal. At most 74 documents are written, including the
journal, and the journal is capped at 128 KiB. Preview uses a read-only transaction. Restrict
post-release readback to the approved internal TestFlight scope and record the exact TestFlight
build and serving revisions. Verify that fresh sync redirects retain custody, Home shows one
card for the same claimed speech, and separate speech remains present.

## Backfill and repair (per owner)

`CONVERSATIONS_V3_BACKFILL=off` by default. While it is off, nothing below runs. The switch is
not per owner: turning it on only lets runs that an operator planned start. A run is one owner and
one window, and it re-derives that owner's completed legacy `omi`/`phone` conversations
in `[since, until)` through the live builder and notes path. Code: `utils/conversations/v3/backfill.py`.
Operator: `backend/scripts/conversations_v3_backfill.py`, with the prod-operator tier (Firestore
only). Owners come from a file and print only as `owner[N]`. Output is counts and run ids only.

```bash
S=backend/scripts/conversations_v3_backfill.py; O=/path/to/owners.txt   # one uid per line, 0600
PYTHONPATH=backend backend/.venv/bin/python $S run --owners-file $O --days 2 --dry-run   # reads only
PYTHONPATH=backend backend/.venv/bin/python $S run --owners-file $O --days 2             # plans, waits
PYTHONPATH=backend backend/.venv/bin/python $S status --owners-file $O
PYTHONPATH=backend backend/.venv/bin/python $S resume --owners-file $O --run RUN_ID      # stalled/blocked
PYTHONPATH=backend backend/.venv/bin/python $S undo --owners-file $O --run RUN_ID [--dry-run]
PYTHONPATH=backend backend/.venv/bin/python $S run --owners-file $O --days 2 --mode rederive
PYTHONPATH=backend backend/.venv/bin/python $S run --owners-file $O --since 2026-11-19T00:00:00Z \
  --until 2026-11-20T00:00:00Z --mode rederive-live --dry-run                            # live windows
```

- **Plan.** The window is cut into partitions of at most 48 documents. Each cut is at a recorded gap
  of five minutes or more, the live hard boundary, so no live stretch spans two partitions. A gap-free
  run over the cap is cut at its largest gap, and the plan reports it as `forced_cuts`. Gaps come from
  row `started_at`/`finished_at`; a legacy row whose late text never moved `finished_at` can show a
  gap the live speech-level cut would not, so rarely one live stretch is split at a partition edge.
  `legacy_candidates` counts rows by metadata; the estimate's `sources` is the loaded count. The dry-run
  loads every partition as the builder will and prices it: one outline per stretch, plus notes or
  task-only calls by word count, at the gateway Luna card. The windows are known only after the
  outline, so treat the estimate as a planning number. Gateway usage has the actual spend.
- **Run.** The script writes `users/{uid}/conversations_v3_backfill_runs/{run_id}`: operator,
  window, planned and served code SHA, per-partition counts and outcome, and no content. It also
  writes a start marker in `users/{uid}/conversations_v3_backfill_starts` (account deletion purges
  it with the owner's data). The five-minute sweep starts the run
  when the switch is on. Each partition then runs as one task on the `conversations-v3-backfill`
  queue, one dispatch at a time: an outline pass under its own `backfill-builder` lease (never the
  live builder's), then notes through the live `_process` until a 20-minute step deadline. Notes for
  historical rows use their own `v3_backfill_process_pending` marker, so the live sweep and the live
  queue never pick them up. Owners run one after another. A new run is refused while the owner has a
  planned, running, blocked or undoing run: resume or undo it first.
- **Accuracy.** Derive uses the live stretches (five-minute silence, manual cuts, duplicate-capture
  removal), outline prompt and model, planner, visibility rules, the `CAPTURE_END` notes trigger
  (relevance, speaker resolution, meeting context, media/short-clip floors), the notes models,
  context and entitlement checks. Backfilled rows differ in one way: `process_conversation` takes no
  derived effects for them, the same as silent backfill. That means no memories, tasks, apps,
  folders, vectors, notifications, duplicate-capture links or created webhooks. A legacy manual stop
  is read from the row's `relevance_decision.trigger == client_finalize`. Rows without that record
  are treated as silence-ended.
- **Home.** Each legacy donor becomes a hidden source: `recording=True`, `backfill_superseded`, and
  `v3_backfill_run`. Its `structured` notes and summary are kept, and the original values of every
  field the conversion touches are kept in `v3_backfill_prior`. Derived rows carry `backfilled=True`
  and `v3_backfill_run`. Home shows the v3 rows and not the legacy ones, so there are no duplicate
  cards. Legacy rows that are private, discarded, imported, locked or unreadable stay as they are,
  and so does a row no window claims (no usable lines after duplicate-capture and deleted-span
  removal); the ledger counts those as `sources_unclaimed`.
  Deleting a backfilled row never arms the donor's audio purge.
- **Resume, re-derive and undo.** A redelivered or resumed partition loads its own run's donors and
  derived rows and plans over them (adoption, not delete and recreate). `--mode rederive` rebuilds
  rows that were already backfilled in the window after a pipeline fix. It reuses each row's id,
  re-runs outline (when its inputs changed) and notes, and retires copies that no rebuilt window
  claims. A window that would merge rows from two different runs blocks with `rederive_mixed_runs`,
  so undo stays scoped to one run. Edits made to backfilled copies are not kept. `undo --run` takes both the backfill and the live
  builder leases before it lists the run's documents, so no pass commits while it works. It refuses
  while either is held or a notes write for the owner is in flight, and records the refusal in the
  ledger (`undo.reason`); rerun it. `undo` and `resume` exit 1 when no listed owner has the run.
  Otherwise it works one connected group at a time (donors and the copies that claim them): in one
  transaction it restores every donor field exactly and deletes the group's copies, so nothing is
  hidden or doubled partway. It writes no tombstones and touches no audio. A group in which the owner
  deleted a copy (a deletion tombstone for a copy id, or a donor deleted span added after the run;
  both read inside the transaction, so a delete racing undo is seen) stays as backfilled v3, so undo
  never resurrects a deletion; its surviving copies' owed notes move to the live notes marker (the
  deleted copy's notes are never written). Totals and removed copy ids are written in each group's own
  transaction. If the owner deletes a copy in the instant undo removes it (before the delete path
  writes its tombstone), the legacy row is visible again: undo lists those copy ids as
  `deleted_during_undo_ids` (every attempt's removals are checked), so delete the matching legacy
  rows by hand. A run with kept groups or a raced delete ends `undone_partial`, never `undone`, and
  the operator exits 1. A group whose copy a live builder pass extended with recordings captured
  after the run (the copy then holds live capture as well as donor lines) also stays as v3, counted
  as `groups_kept_live`/`donors_kept_live`. A group containing a copy stamped with another run
  uses the same counters. Undo leaves the other run’s rows and notes obligations untouched. The ledger
  records `groups_kept_deleted` and `donors_kept_deleted`; `undo --dry-run` prints the group count
  and `donors_deleted_by_owner_min`, a lower bound (it counts deleted spans and deleted copies
  recorded on donors, and misses only a delete whose claim release has not run yet). Undoing a run
  already `undone` or `undone_partial` reports its recorded result and changes nothing. A group
  that is both live-extended and owner-deleted counts as kept-deleted. A group whose reads (two, plus one per donor and three per copy) would exceed 500 is
  refused (`undo_group_too_large`); partitions keep groups far below that. Undo a re-derive by undoing the original run;
  `undo` on a re-derive run id says so and exits 1. Not undone: outline cache entries, speaker-resolution and media-boundary
  evidence that the notes path wrote, and gateway spend.
- **Blocked.** A partition over the loader's 128-document limit, a planned id that is already a live
  row (`target_exists`), a tombstoned window, or a converted donor that no longer reads
  (`backfill_source_unreadable`; its copies are kept), a re-derive in which a converted donor no rebuilt window claims
  (`backfill_donor_unclaimed`; when the owner deleted that donor's copy, undo keeps it, so undo the
  run and plan a new one around that range instead of resuming), or account deletion starting mid-drain (`account_deletion`;
  no further transcript goes to the notes model) blocks the run. One owner's blocked plan prints
  its reason and the operator continues with the next owner (exit 1). The partition and its reason are
  recorded in the ledger. Fix the cause, then `resume`. Never describe a blocked or partial run as
  complete. `status` shows partitions committed, windows, Home-visible rows, outline calls and
  notes processed or failed.
- **Live re-derive (`--mode rederive-live`).** Replans one owner's finished live v3 windows in
  `[since, until)` from their source recordings with the current planner, after a planner fix (the
  live builder keeps finished windows as they are). `until` must be at least 15 minutes ago.
  Partitions hold up to 192 documents (the loader refuses more than 256). Same lease, queue, outline
  and notes path as a backfill; rebuilt rows are stamped `backfilled` and `v3_rederive_live_run`, so
  their notes take no derived effects and they never fan out again.
  - Never touched: open windows and every source they hold, rows that overlap `since` or `until`,
    sources that are pending, unsealed, still transcribing, failed, purge-pending, private, deleted,
    legacy backfill donors or within a claims update of Firestore's 1 MiB document limit
    (`size_limit`, reported by the dry-run; and every row on them), and rows that are edited (`user_title`,
    corrections, speaker assignments, star, folder, photos, kept), locked, shared, private,
    discarded, deleted, backfilled by a legacy run, unreadable or still owed notes. These are offered
    to the planner as published finished rows, so their speech, claims and audio stay theirs. The
    ledger counts each as `protected_<reason>` (deleted rows included: their claims still fence) or `sources_blocked_<reason>`,
    plus `sources_with_deleted_spans` (deleted spans are never replanned) and `sources_unclaimed`
    (sealed live speech no window ever claimed; the run makes new cards of it, so check it first).
  - Adoption: a rebuilt window keeps the id of the earliest row it absorbs. A rebuilt window equal to
    its row (speech, bounds, claims and Home decision) is not written and its notes do not re-run.
    Every other row it absorbs is retired as a sync bridge (`deleted`, `discarded`,
    `sync_merged_into` the survivor, `v3_derived=false`): reads by id follow it, and no v3 read
    treats it as a deletion. The survivor lists its bridges in `sync_merged_from`, so deleting it
    purges them, as with a sync merge. Its claims leave the sources in the same commit. No audio purge is
    armed or cancelled.
  - Dry-run: reads only and calls no model. Before counts are exact; `windows_after` and
    `visible_after` replan with one outline chapter per stretch, so the outline can only add windows
    and retire fewer rows than `rows_retired_est`. Spend: one outline per stretch plus notes per
    window after. The run's ledger records the exact `windows_after`, `visible_after`,
    `rows_rebuilt`, `rows_created`, `rows_unchanged`, `rows_retired` and `outline_calls`.
  - Use `--historical-sitdown` for the 900-second gap and 3,600-second landing lock. It takes
    one owner and explicit bounds, with the end at least an hour old. Partitioning refuses forced
    cuts, and the estimate and worker verify seams using decoded speech. Missing landing timestamps
    and unsettled stretches block the partition. The estimate still uses placeholder outlines.
    Before scheduling an approved repair, verify that every backfill task worker serves this
    code with cohesion enabled and both exact timing settings. The run records the timing pair
    and each derive attempt checks it against the worker configuration. Pause dispatch before
    routing an unfinished timed run to an older worker.
  - Blocked: `rederive_live_open` (speech within five minutes of now), `rederive_live_boundary` (a
    rebuilt window would cross `since` or `until`), `rederive_live_outline_failed` (the outline fell
    back; never committed as failed tiles), `rederive_live_coverage` (a row's speech would be lost),
    `rederive_live_donor_tasks` (a planned retirement would strand standalone tasks),
    `document_too_large` (a source's planned claims would cross the document limit; checked before
    any write), `backfill_partition_budget` (the final commit would exceed the write cap) and
    `rederive_live_range_overflow` (the partition's time range holds more documents than one pass
    loads; plan smaller partitions). A
    commit that fails after earlier batches landed leaves the partition blocked: `resume` replans it
    (rows this run already wrote are replanned, their first prior kept), and `undo` is exact from
    either state.
  - Undo: before each commit, the run writes every changed, created or retired row's stored document
    and claim positions to `conversations_v3_backfill_runs/{run_id}/conversations_v3_rederive_priors` (purged with the account
    and after a finished undo; never written for a conversation already deleted or once account
    deletion began). Conversation deletion checks for priors by the requested ID and known bridge
    IDs, including when the worker stopped before stamping a row. Re-protection empties old-level
    priors for the same scope, including unstamped rows and same-target retries. Emptied priors
    become `purged` stubs and undo refuses those runs.
  - App deletion and re-protection page only the owner's live re-derive runs, 200 IDs at a time.
    For `L` matching runs and `D` distinct conversation and bridge IDs, the lookup costs at most
    `L + 1` billed ledger reads and `L × D` prior point reads per attempt before transaction retries.
    Owners with no matching runs use one minimum query read and zero prior reads. The November 12
    phone cascade observation of about 1,400 deletes per day is a volume reference. The collection
    budgets allow 6,000 additional ledger reads and 12,000 prior reads per day, based on 2,000
    combined deletion and re-protection attempts at averages of three and six reads respectively.
    These are planning assumptions. Revisit the estimate with actual per-owner run history,
    duplicate attempts and migration batch sizes if observed traffic exceeds that scenario.
    [Firestore query billing](https://firebase.google.com/docs/firestore/pricing#minimum-charge-for-queries)
    A failed commit drops the copies of rows it did not write (a resume records them again).
    Each partition reads only its own copies, by id; `resume` and `undo` check every copy of the run
    once. A run whose undo refuses for good keeps its copies until the owner deletes the touched
    conversations or the account; delete the run's `conversations_v3_rederive_priors` only with the
    owner's approval, since it gives up the undo.
    A capture longer than one partition crosses both partitions' edges: the dry-run reports it as
    `windows_crossing_edge`; widen `since`/`until` around it or leave it.
    Restores are exact apart from the commit hook's `home_source_version` and
    `home_content_invalidated` stamps.
    `undo --run` keeps both builder leases renewed during preflight, refuses in-flight notes or
    lost leases, then restores each group of
    rows that share a source in one transaction: stored documents back exactly, created rows removed,
    each source's claim list back in its original order. It refuses (`undo.reason`) after the owner
    deleted a rebuilt row (`owner_deleted_rebuilt_row`), after the owner edited, shared, locked,
    merged or retitled a row the run wrote, created or retired (`owner_edited_rebuilt_row`; compared
    against the owner-surface digest each settled partition records), or while a newer live run
    restamped one (`undo_newer_run_first`: undo that one first). A standalone task linked to a card
    scheduled for removal also blocks undo (`undo_created_row_has_tasks`). The run checks all such
    cards before restoring any group and rechecks each group inside its transaction, including
    cards already hidden by an interrupted undo. Refinement absorption, repair retirement and undo
    each write a content-free, owner-scoped marker in the same transaction that hides the card.
    A linked task create reads that marker in its write
    transaction and checks the card itself only on a hit. The source-link switch leaves
    ordinary missing links alone when off. Account erasure removes the markers.
    An interrupted undo is rerun as is:
    rows it already restored, and created rows it already hid (`v3_rederive_live_undone`), are
    finished rather than refused. It also refuses once account deletion began (`account_deletion`),
    and before restoring anything when a group of rows sharing sources is too large for one
    transaction (`undo_group_too_large`). A later live speech append to a rebuilt row is
    replaced by the restored document. Before a partition settles, the run's own notes may discard a
    rebuilt card or add app results to it, so an owner discard or app run on that card in those few
    minutes is not told apart from the run's; undo the run only after it settles. Not undone: outline cache entries and gateway spend.

Rollout owner: lead2. Step 0: set CONVERSATIONS_V3_FIRST_APP_BUILD through the shared runtime source
from the first TestFlight build containing this PR. Then dev named accounts,
live/sync/late qualification and
current App Store/TestFlight fallback acceptance; prod named cohort only. Step 1:
beta in prod after that acceptance. Step 2 expands to all owners with a recent
v3-capable app. Keep the stage at beta until lead2 records a full clean beta hour
before merge. Reconcile 5xx must be below 1%, reconciles must commit every hour,
pending recordings older than one hour must be near zero, outline calls must be
at most one per conversation, and late rewrite cost share must be at most 5%.
First-speech visibility, end-to-summary latency, conversations/calls/cost per
user-day, and share/delete/processing error rates must stay clean.

Use production request logs and approved aggregate builder and accounting
readbacks for the pre-merge gate. Missing samples do not qualify the ramp.
Verify that the backend-sync GMP profile exposes the builder series after
the train, then repeat the gate readout at one and four hours. Stage rollback
or kill switch affects new intake only; previously marked recordings continue
draining.

Delete the old episode implementation in a follow-up only after stage all for
14 days, kill switch unused for seven days, episode calls below 1% of active
mobile sessions by app-build bucket, and completed/sample-verified 30-day backfill
for every active pendant owner (consecutive per-owner runs of at most 31 days each; the partitioned
runner above replaces V3-BACKFILL-30D-PARTITIONS and still has to qualify on named owners first). Episode routes continue returning disabled.
No source test, green CI, or generated client check is device acceptance or a
measured production outcome.
