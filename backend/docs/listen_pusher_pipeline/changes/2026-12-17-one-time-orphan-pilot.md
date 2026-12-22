# One-time capped stale-orphan pilot

SCA-6701 adds an optional `SELFHEAL_MODE=pilot` path to the existing durable
`SERVER_RECOVERY` finalizer. The overall self-heal mode remains off by default.
Within pilot mode, `SELFHEAL_PILOT_ENABLED` defaults on. False or invalid
explicit values stop new admissions. `SELFHEAL_DRY_RUN=true` exits before the
candidate scan.

## Cohort and ramp

A complete status-only scan is capped at 1.5 million rows and stages one
globally oldest-first cohort of at most 5,000 eligible rows. An incomplete scan
fails closed. Its immutable boundary and row manifest persist in
`selfheal_pilot_runs`, so restart and redeploy continue the same cohort instead
of selecting a second batch. Outstanding admissions ramp from one to five
after one verified heal, then to ten after five. Any verified recovery failure
stops new reservations.

## Spend controls

The hard all-in cap remains $100. Before the row-count cap is checked, each
admission reserves configured per-row maximum liabilities from
`SELFHEAL_PILOT_MAX_NOTES_USD_PER_ROW`,
`SELFHEAL_PILOT_MAX_DIARIZATION_USD_PER_ROW`,
`SELFHEAL_PILOT_MAX_EMBEDDING_USD_PER_ROW`, and
`SELFHEAL_PILOT_MAX_DOWNSTREAM_USD_PER_ROW`. The configured rates
`SELFHEAL_PILOT_DIARIZATION_USD_PER_AUDIO_MINUTE` and
`SELFHEAL_PILOT_EMBEDDING_USD_PER_CALL`, enabled gateway accounting, and
`OMI_LLM_GATEWAY_FEATURE_MODE=gateway` are required. Missing, unreadable or
unpriced cost data stops admission. The $0.02 notes value is a budget target,
not the per-row liability or an admission stop threshold.

Hosted diarization and speaker embeddings prepay each attempt. Before every
text or embedding attempt, the gateway reserves a rate-card bound that includes
retries and fallbacks. Unbounded outputs, tool use and unsupported modalities
are refused. Holds remain outstanding through verification until priced events
arrive; the last event releases unused liability for a terminal row.

## Verification, privacy, and rollback

The manifest stores each admitted row's uid, conversation id, admission time,
cost by call type, and Home visibility before and after recovery. The durable
run record keeps admitted, healed, failed and refused totals and the refusal
histogram. Expired leases remain pending. A retry first recovers a matching
pilot job committed before manifest confirmation.

Account erasure fences staging and removes cost events before deleting their
parent row. The run stores no cohort boundary path. A spend halt still verifies
already-admitted rows in Home but starts no new work. Setting
`SELFHEAL_PILOT_ENABLED=false` stops future admissions; already-dispatched
finalization jobs remain owned by their existing worker. This change adds no
runtime configuration or arming and performed no production read.

## Durable recovery and Home contract

A stale `in_progress` row with content can also be finalized by the always-on
backend reconciliation sweep (or the opt-in self-heal sweep) as a
`SERVER_RECOVERY` admission on the same conversation id —
never a new conversation — through this same durable job ledger. The recovery
run reuses normal persistence but is fenced by a pre-persist structured guard:
kept output carrying only the deterministic minimum raises before the
completed-status transaction. A kept, plain, decoded conversation whose enrichment
returned no structure at all completes on the deterministic minimum unless
`LISTEN_FINALIZATION_EMPTY_STRUCTURE_MINIMUM_ENABLED` is off (default on; see
`2026-11-12-capfix-finalization.md`). With quiet recovery enabled, an
eligible kept short capture can also settle on the minimum before paid notes
and records `kept_minimum/content_below_floor`.
An explicit relevance discard is a valid
terminal outcome without rich structure only when the sweep verifies its
persisted server-recovery verdict and preserved transcript and audio IDs. With
`LISTEN_FINALIZATION_RECOVERY_MINIMUM_TERMINAL_ENABLED`, a clear rule-level
ordinary discard (empty transcript, filler, mic check) skips the paid notes
model and is recorded as an explicit server-recovery discard, the same verdict
capture-end processing reaches; it stays restorable through Show discarded.
That discard requires strict decoding of the stored transcript and never
writes its blob or compression marker. The persistence transaction rechecks
protected structure, user title and `sync_relevance_user_kept`. A post-admission
edit or restore refuses the discard before any content or decision write and
takes the existing typed-minimum terminal path: the row remains visible,
the job is dead-lettered, and self-heal reports `dead_letter` rather than
verifying a contradictory discard. The finalizer also carries the stored
restore marker into relevance assessment, so a restored row never receives
a discard decision.
The sweep verification queue has a one-hour admission deadline. It releases
expired queued jobs, expired leases, and completed jobs whose conversation
never completed before scanning for new admissions in the same tick. A live
lease remains protected. Legacy entries use job creation time; entries without
a timestamp receive a fixed first-observation deadline. BYOK-blocked jobs
never occupy verification slots. Expiry does not verify content, clear job
ownership, or mint another recovery generation: the durable reconciler owns
platform-key replay and the BYOK policy owns blocked jobs. Completed-job
timeouts page once per tick with an aggregate critical alert; content shrinkage,
job-binding and other completion refusals still page individually.

Any other minimal result ends the job on its first occurrence instead of
retrying the same content. That lease-fenced terminal write sets a still-bound
conversation to completed and visible with its transcript retained; explicit
reprocess remains available. Provider and parser failures
stay on the ordinary retry budget. Turning the flag off restores the previous
retry behavior.

Failure terminals publish completed rows with an explicit relevance verdict in
the same transaction. Valid prior decisions survive. Missing decisions use
strict transcript decoding and audio-source deterministic rules; ambiguous
content gets a bounded path-specific policy keep. Calendar, photos (including
legacy children), restores, rule keeps and wake words protect new discards.
Unavailable calendar evidence keeps conservatively. No paid scorer runs;
server recovery's existing keep policy and feature-gated rule skip are unchanged.
See [the complete writer audit](../../audits/discard-decision-paths.md).

Kept rows receive `deterministic_minimum_title` when untitled; real/user titles
survive, and home read neutralization preserves them including when a blank
`user_title` is present. `HOME_NEUTRAL_MINIMUM_TITLES` defaults on and affects
only floor/short server minimums and loaded eight-word lazy placeholders; off
preserves stored titles. It performs no transcript refetch.
`HOME_HIDE_BELOW_FLOOR_ROWS` (default on) controls floor/minimum
visibility. `EPISODE_OUTPUT_LANGUAGE_PIN=off` restores preference-then-capture
resolution for conversation notes; valid capture tags also survive
when no transcript segments were supplied.

See the [lifecycle contract](../conversation-lifecycle.md#one-time-capped-stale-orphan-pilot).
