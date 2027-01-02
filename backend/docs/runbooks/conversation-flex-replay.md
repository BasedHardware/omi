# Conversation Flex and outline cache replay

SCA-4247 uses the existing Luna lanes.
Structure gets a shared budget at the notes step for durable Cloud Tasks
CAPTURE_END, [inline background rollover](../listen_pusher_pipeline/changes/2026-12-17-background-notes-flex.md)
and automatic SYNC_UPDATE outbox work. Waited and promoted work, streaming, BYOK and caller-selected tiers stay outside this path. A keyed notes operation
qualifies under the same rules ([contract](../listen_pusher_pipeline/changes/2027-01-02-keyed-notes-flex.md)):
one Flex attempt, then at most one Standard attempt, inside its single claim. Only
conv-structure accepts scoped tool turns. Its 110-second window shrinks across
the agent and one-shot recovery. Agent turns also leave five seconds for
transport before forced submit. A 75-second submit point allows up to 30 seconds
of Flex and 40 of Standard. Below 52 seconds, send no structure budget.
The gateway retries at most one confirmed receipt-free Flex 429 when it fits.
A scoped structure, summary, memory-lane, action-item or app-result timeout can
spend the Standard reserve even if the first attempt also bills. Attempts share
the original request deadline.

SCA-4247 uses `flex_first` with a required backend budget for structure, outline,
app results and action items, plus scoped `flex` for `memories` and `memory-l2`.
Removing a lane from `LLM_GATEWAY_FLEX_FIRST_LANES` returns it to Standard.
Setting `LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX=off` disables outline, app results
and action items. None uses legacy Flex when scoped retries are disabled.
Deploy the matching gateway code and list together. Restore the prior list
before rolling back to a gateway without the background-only guard.

Only bounded background notes leases admit short tasks (27s cap, 14s Standard)
and app results (57s cap, 40s Standard). Automatic finalization also admits app
results alongside memory lanes (`memory_l1`, `memories`, `memory_l2`) in the
shared derived-effects window. All non-baseline expansions (`conv-structure`,
`memories`, `memory-l2`, 58–60s outline windows, `conv-app-result`,
`conv-action-items`, and >110s V3 summaries) require healthy fleet admission
(`<5%` Flex HTTP 429 in `flex_admission.py`). At 60s and above the existing
outline policy applies. Keep the 15s publication reserve. Compare matched 24h
Standard cost shares by lane and combined after full serving. Stop expansion
above 5% Flex HTTP 429 or below a 60% relative reduction in Standard share.

Only an authenticated builder task can request nonstreaming Flex for a finished,
non-manual outline with headroom before close + 2 hours, or one already past it
(nothing is left to protect there). It reserves 45 seconds
for Standard and 15 for publication, with at most 110 seconds of gateway time
per builder pass. A foreground open can take the existing lease during the
background model call. The old token cannot publish, although a provider call
already in flight can still charge. The Flex attempt has its own counter and
leaves both realtime attempts available. On a background gateway timeout the
builder can publish the deterministic outline within its publication budget.
The fallback stays out of the result cache so an open can try Standard.
Check [recording-detail recovery](../listen_pusher_pipeline/changes/2026-12-10-v3-flex-outline-open-recovery.md)
separately from summary takeover when validating an open race.

Set `LLM_GATEWAY_BACKGROUND_FLEX_RETRY=off` in the gateway and backend to disable
scoped Flex. Structure never enters legacy Flex-first. Other configured lanes may. Legacy Flex-first
can fall back to Standard on non-timeout failures. To roll a lane back to
Standard, exclude it from `LLM_GATEWAY_FLEX_FIRST_LANES`. Set the lane list to
`off` to disable every listed lane and turn off the separate outline Flex arm
for an all-Standard rollback. `LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX` (backend and
gateway) and `OMI_OUTLINE_CACHE_PREFIX` (backend) served on in production and
graduated to a code default of on on 2026-12-17 (David approval). Set either key
to `off` to roll its arm back without a redeploy.

V3 summaries have their own gateway switch, `LLM_GATEWAY_BACKGROUND_SUMMARY_FLEX`
(SCA-6906). It defaults off, so turning outline Flex on in the gateway leaves
summaries on Standard. The backend still sends the summary budget while
`LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX` is on in the backend; only the gateway
summary switch spends it on Flex. The paired replay turns both gateway switches on.
The summary switch is on in prod (David 2026-12-16); a summary Flex timeout falls back to
Standard within the 42-second reserve. `omi_conversations_v3_outline_route_total{route}`
counts each builder outline dispatch as `flex` or the reason it went to Standard. Prod pins
`LLM_GATEWAY_FLEX_FIRST_LANES=omi:auto:memory-l1,omi:auto:conv-structure,omi:auto:conversation-v3-outline,omi:auto:conv-app-result,omi:auto:conv-action-items`.
Restore `omi:auto:memory-l1` alone to roll back all four background-only Flex-first lanes.

An eligible leased summary can add 42 seconds once to a 120-second Cloud
Tasks pass. Up to 147 seconds reach the gateway (105 Flex and 42 Standard),
bounded by remaining pass time less five seconds and by close + two hours
less 15 seconds while that deadline is still ahead. The SDK timeout is 152
seconds with no retries. If the original pass cannot fit 12 seconds of Flex,
42 of Standard and five of transport, it gets no extension. Publication and
subsequent memory admission keep the same pass clock; the v3 memory stage opens
its shared memory scope (`memory_l1`, `memories`, `memory_l2`) whenever at least
42 seconds remain. Compare [summary latency from speech landing](../listen_pusher_pipeline/changes/2026-11-30-v3-summary-latency-observability.md)
and check [continuation after a settled summary](../listen_pusher_pipeline/changes/2026-12-13-budget-yield-continuation.md)
when a later stage runs out of time.
An explicit recording detail open can take over the model lease and use the
Standard summary-open lane. The previous token cannot persist a result. The gateway requires the
summary-specific budget header, which old backends do not send. Roll the
foreground backend services to the preemption-capable revision before the
background task handler starts sending the new header.
`LLM_GATEWAY_FLEX_FIRST_LANES` does not admit either V3 summary lane.
First-open generation gating is independent. Set the gateway summary switch off to
roll back summary Flex alone. Keep the backend and both gateway Flex switches off
to roll back scoped V3 summary and outline dispatch.

## Outline cache controls

Release can set `LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE=off` on the gateway alone.
Verify the serving revision and effective environment. Both Python and Go
remove the OpenAI outline key, options and all part breakpoints, including
caller markings. Leave the backend prompt switch `OMI_OUTLINE_CACHE_PREFIX`
unchanged. Compare matched 24h increases in `llm_gateway_accounted_tokens_total`
for lane_id="omi:auto:conversation-v3-outline", payer="omi", provider="openai",
split by token_type and traffic_type. Check cache_write, cached_input, prompt
and priced cost. Implicit provider caching can still report writes.

For a separate Release-approved Python canary, enable explicit caching (default
on) and set `LLM_GATEWAY_OUTLINE_SHARED_PREFIX=on` only on the canary. With
explicit off, sharing is inert. Only the exact first compact or original
instruction block on authenticated, Omi-paid GPT-6 Luna requests qualifies.
Keep Go owner-scoped. Compare against implicit control including write costs,
timeouts and publication latency. Read the token-weighted ratio over a full
serving window, including misses. Check for nonzero prompt volume first.

```promql
sum(increase(llm_gateway_cache_read_tokens_total{lane="omi:auto:conversation-v3-outline",mode="shared_outline"}[24h]))
/
sum(increase(llm_gateway_cache_prompt_tokens_total{lane="omi:auto:conversation-v3-outline",mode="shared_outline"}[24h]))
```

Stop immediately for any private data before a shared breakpoint. Stop if the
ratio stays below 40%. Set shared prefix off (default) to restore owner keys
and transcript markings, or set explicit off to restore implicit caching.
Do not credit savings until the matched cost readback.

Both V3 summary lanes use explicit caching for the system instructions and
schema. The user transcript follows the cache breakpoint. Restore their previous implicit mode by reverting the two lane
entries in `cache_policies.yaml` and rolling the gateway.

## Offline gate

Use approved fixture transcripts or synthetic fixtures. Run the baseline and each
candidate independently on the same model with isolated result caches. Include
standard streaming versus nonstreaming Flex, legacy versus stable prefix, and a
write-opt-out control using explicit cache options with no marked breakpoint.
Blind output graders to the variant. Replay open and append races, and chat and
search both before and after the existing extraction deadline.

For each lane and comparison arm, record at least 300 paired cases in a JSONL file
with no prompt or response text. Provide:

- `id`, `lane`, and `tags` for the case and `expected_boundaries` for outlines.
- `baseline` and `candidate` objects with `model`, `schema_ok`, `grounded`,
  `critical_errors`, `missed_promotions`, `duplicate_publications`,
  `due_extractions_pending`, and `deadline_met`. Count critical timeline,
  factual or ownership errors during blind review.
- For outlines, add each arm's `boundaries` (numbered starts, excluding the mandatory
  first line), `title_ok`, and `foreground_ms` in foreground cases.
- Attach provider `usage.prompt_tokens` and
  `usage.prompt_tokens_details.{cached_tokens,cache_write_tokens}` for each arm.
  Sum usage across attempts when measuring cost, including fallback and retries.
  Record a zero only when the corresponding usage field is known to be zero.

Run `python backend/scripts/evaluate-conversation-flex.py <lane> <receipts.jsonl>`.
The evaluator requires at least 30 distinct pairs per required stratum, with
at least 100 foreground outline pairs for the p95/p99 comparison. Tags can
overlap. It reports the counts, checks the paired noninferiority bound at one
percentage point, and prints weighted cache hit shares for both arms. Compare repriced cache reads and writes separately over
matched traffic at the same rate card before booking savings. The Nov 24 baseline
in SCA-4247 was 9.05% of outline input tokens reported as cache hits.

### Synthetic transport replay

Run from `backend/` using the backend Python environment. Use a fresh
output directory outside the checkout.

```sh
omi-heavy run --wait 60 --timeout 120 -- .venv/bin/python scripts/replay-conversation-flex.py conversation-v3-outline "$out/outline.jsonl"
omi-heavy run --wait 60 --timeout 120 -- .venv/bin/python scripts/replay-conversation-flex.py conversation-v3-summary "$out/summary.jsonl"
omi-heavy run --wait 60 --timeout 120 -- .venv/bin/python scripts/evaluate-conversation-flex.py conversation-v3-outline "$out/outline.jsonl"
omi-heavy run --wait 60 --timeout 120 -- .venv/bin/python scripts/evaluate-conversation-flex.py conversation-v3-summary "$out/summary.jsonl"
```

The replay exercises the gateway's request shaping and scoped dispatch
with an in-memory upstream. It uses scripted outputs, a virtual clock,
and modeled publication events. Each arm has its own in-memory state.
The grader receives only the fixture, output and source revision.
Receipts include an attempt record even when usage is absent. The aggregate
includes reported synthetic usage only, and `usage_complete` records gaps.
Model-quality, live latency, extraction freshness and cost still require
an authorized provider-backed replay.

The replay models an explicit recording-detail open after a terminal
background outline timeout. The builder publishes a deterministic fallback
outside the result cache. A later explicit open runs Standard in a separate
request. The route probe covers both
the detail GET and the summary stream. It verifies that Standard fills the
outline cache, retains the conversation ID and projected title, and rearms
notes. See `test_detail_open_recovers_terminal_flex_outline_with_summary_gating_off`
in `tests/unit/test_conversations_v3_review.py`.

`OMI_V3_SUMMARY_FIRST_OPEN_GATING` is retired (2026-12-17): the backend no longer
reads it, and setting it has no effect. `OMI_V3_UNOPENED_DELAY` (SCA-3655) replaces
it. Ignore any later instruction in this runbook to enable it.

The summary timeout cases spend the Standard reserve after the timed-out Flex
attempt and publish the Standard answer. The timed-out Flex attempt stays in the
record with indeterminate usage.

## Gateway readback

`omi_flex_skip_total{lane_id,reason}` counts each Standard dispatch on the eight
Flex-eligible lanes once. The backend counts calls it sends without a budget.
The gateway counts calls that arrived with one. Sum across services:
`sum by (lane_id, reason) (increase(omi_flex_skip_total[24h]))`.

| reason | counted by | meaning |
|---|---|---|
| `waited` | backend | No background owner declared a window: a reader, promotion or manual trigger |
| `request_deadline` | backend | The call runs inside an HTTP request deadline |
| `pass_budget_low` | both | The pass, publication or caller window cannot fit Flex plus the Standard reserve |
| `tool_turn` | both | The notes agent's forced submit closed the window, or the lane takes no tool turns |
| `single_dispatch` | both | The operation allows one attempt, or an outline already spent its background attempt |
| `admission_gate` | gateway | `flex_admission.gate` is closed |
| `flex_429`, `flex_timeout` | gateway | Flex was tried and Standard finished the call |

Kill switches, BYOK and failures that end dispatch are not skips.

Use `sum by (lane_id) (increase(llm_gateway_flex_first_total{outcome="attempt"}[24h]))`
as the attempt denominator for both legacy and scoped Flex after this release.
Use provider-confirmed Flex usage to measure served share. The old
`flex + fallback_standard` proxy does not capture intermediate rejections or
terminal attempts and is only suitable for pre-change windows.

Release is contingent on the paired gate, SCA-3677 transcript access, SCA-3655
open promotion, and SCA-3657 chat/search freshness. The local deterministic
transport and concurrency checks do not measure model quality or served spend.

`OMI_V3_SUMMARY_FIRST_OPEN_GATING` defaults off. With both first-open switches off, summary
reads keep the existing generation path, background enrichment proceeds
without waiting for a detail open, and the existing background processing
marker retains its queue semantics. Enable only after SCA-3677 preserves
full MCP and API agent read access to deferred conversations. Set the
switch back to `off` to restore the default behavior. The switch is
independent of the background Flex recovery and outline switches.

## On-demand first summary (SCA-3655)

Deploy the detail and streaming readers before setting `OMI_V3_UNOPENED_DELAY=on` on a canary builder.
The switch defaults off. Admission excludes MCP keys, OAuth grants and developer keys, including revoked
credentials still present: hosted MCP and API/OAuth accounts stay fully eager. The answer lives in Redis
`v3:agent_reader:{uid}` (`database/agent_reader.py`): every authenticated hosted MCP request stamps `1` for
30 days, so an active MCP account costs admission no Firestore read. Every other admission checks credentials
(at most three indexed one-document reads). Cache only positive results for 30 days. A failed lookup keeps
eager processing. Manual Finish, rewrites of written notes and hidden rows stay eager.
Late speech on an unopened card still waits for its first open.

An admitted automatic conversation publishes its transcript, title and outline as `completed` and carries
`v3_unopened=True` with `v3_process_pending=False`. There is no deadline: no pending scan, sweep, retry or
memory redrive reads or wakes it. Only an explicit GUI open (detail read or summary stream with
`X-Omi-Recording-Detail: 1`) releases it, in one transaction that clears `v3_unopened`, restores
`v3_process_pending` and queues the summary as user-ended; the stream writes the summary in the foreground and
the queued task reuses it for memories. Before enabling, verify on the deployed Flutter build that
opening a completed outline from Home returns `tile_state=writing` and streams the summary without a refresh.

A conversation never opened never pays for its summary or memories. A conversation already deferred
stays deferred after its owner's first MCP call: agent reads never promote it
(SCA-3677). Turning the switch off stops new admissions; rows already deferred still wait for an open.

Compare a full day of like-for-like traffic. Split `omi_conversations_v3_wakes_total` by source
(`summary_open`) and result, and confirm no sweep wake touches a deferred row. Check fresh transcript list,
search and detail counts against control and ensure agent reads cause zero promotions. Compare matched client
open-to-first-text and open-to-summary p50, p95 and p99 by platform and recording length. Stop admission on a
regression. Compare gateway estimated USD/day for outline, summary, foreground summary and memory L1 by tier,
including retries, adjusted for volume and overlapping Flex changes.
