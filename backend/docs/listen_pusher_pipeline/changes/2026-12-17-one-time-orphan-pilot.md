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

The hard all-in cap is $100. Before the row-count cap is checked, each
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

See the [lifecycle contract](../conversation-lifecycle.md#one-time-capped-stale-orphan-pilot).
