# Finish to Home in 5 seconds: where the time goes

SCA-4434. Line numbers are at `7b733c9de34`. Reproduce the numbers with
`python -m testing.pipeline_lab.finish_latency`.

## Answer

- **A titled card can reach Home in under 5 s at the median when nothing queues.** Without two server timers the model
  gives 3.75 s p50 and 4.38 s p95. With the timers as shipped it gives 8.9 s p50 when one GPU lane is idle, 5.82 s with
  four and 4.98 s with ten. The GPU lane's idle poll makes that difference: each idle lane sleeps up to 10 s and the
  first to wake takes the work.
- **A stored summary does not fit in 5 s** while the notes call waits for the outline call. The model gives 9.38 s p50.
  Streaming the first notes section, or starting notes before the outline ends, is needed. That is SCA-9360.
- **Push delivery is not the bottleneck.** The app's held requests already wake on the same publish as a stream. Both
  show a stored step in about 0.12 s. A stream beats only the 5 s page poll, which is the fallback.
- **Production is far from this model.** The last measured manual End to summary median was 45.17 s (K-065, 2026-12-07,
  `stage_queues` off). The healthy path with every timer accounts for 11 to 15 s of that. The other 30 s or so is
  queues, retries, held transcripts and slower models, which this source trace cannot split. That is the larger prize.

## What is measured and what is assumed

| Basis | Values |
|---|---|
| Timer, read from the source | GPU idle poll 2 to 10 s, commit wake settle 0.5 s, page poll 5 s |
| Measured | GPU transcription 0.41 s mean (SCA-4434) |
| Assumed, healthy and uncontended | Every network, database, task dispatch and model range in `STAGES` and `NOTES` in `testing/pipeline_lab/finish_latency.py` |

The outline model range (0.8 to 2.0 s) decides the result and has not been measured here. After every other stage,
2.7 s is left for it at the median. The titled card stays under 5 s for a 1.5 to 3.0 s call (4.6 s) and misses for a
2.5 to 4.0 s call (5.6 s).

The home census figure of 23.2% within 2 minutes is not a Finish latency. It counts from a recording's `created_at`, so
it includes the conversation itself and recordings nobody ended.

## The path: pendant conversation ended in the app

Milliseconds. "Healthy" is what the model uses. "Can add" is the bound of a wait that only some Ends meet.

| # | Hop | Healthy | Can add | Where |
|---:|---|---:|---:|---|
| 1 | Tap shows a Processing row | 0 | | `app/lib/services/capture/capture_controller.dart:4413` |
| 2 | Seal the open audio file, wait for the disk | 50 to 300 | 2,000 | `app/lib/services/capture/capture_controller.dart:4381`, `:351`, `:4422` |
| 3 | Upload the last file. The 60 s and 300 s holds are released when the capture ends | 200 to 600 | 300,000 if the release is missed | `app/lib/services/wals/mobile_batch_upload_hold.dart:153`, `:9` to `:11` |
| 4 | End request: store the cut, wake the builder | in parallel | | `backend/routers/conversations.py:856` |
| 5 | End answer waits for a preview title. The app's held request starts only after it | in parallel | 3,000 | `backend/utils/conversations/v3/end_title.py:19`, `:175` |
| 6 | Finalizer waits for the live archive commit, re-reading every 500 ms | 0 | 3,000 | `backend/utils/conversations/finalizer.py:159`, `:160` |
| 7 | Intake and record admission | 100 to 300 | | `backend/utils/batch_pipeline/live.py:110` (no upload grace) |
| 8 | Upload-coalescing release scan | 0 | 2,000 | `backend/utils/batch_pipeline/serving.py:1070` |
| 9 | **Idle GPU lane polls for work**, from 2 s doubling to 10 s | 0 to 10,000 per lane | | `backend/utils/batch_pipeline/pump.py:153`, `:316`, `:319`, `backend/config/batch_pipeline.py:297` |
| 10 | Transcription | 410 | | SCA-4434 |
| 11 | Commit wake settles before it walks the log | 500 | 7,500 when the owner is busy | `backend/utils/batch_pipeline/commit_wake.py:77`, `:70` |
| 12 | Without that wake: outbox scan, then serving tick | 0 | 5,000, then 20,000 | `backend/utils/batch_pipeline/projection_outbox.py:23`, `backend/config/batch_pipeline.py:934` |
| 13 | Write the text into the recording | 100 to 300 | 60,000 projection backoff | `backend/utils/batch_pipeline/projection_followup.py:86` |
| 14 | Cloud Tasks delivers the builder wake on the user queue | 100 to 400 | | `backend/utils/conversations/v3/triggers.py:224` |
| 15 | End waits for the account lock, one try a second | 0 | 8,000, then queue backoff from 2,000 | `backend/utils/conversations/v3/end_priority.py:45`, `:46`, `backend/deploy/ops/prod.yaml:200` |
| 16 | Cut held for a transcript still on its way | 0 | 300,000 | `backend/utils/conversations/v3/policy.py:79` |
| 17 | Load, plan, read the outline's background | 200 to 500 | 1,000 of background | `backend/utils/conversations/v3/context.py:53` |
| 18 | Outline model call | 800 to 2,000 | 60,000 | `backend/utils/conversations/v3/models.py:36` |
| 19 | Commit the titled card and publish | 100 to 300 | 60,000 after a lost race | `backend/utils/conversations/v3/service.py:2294`, `:115` |
| 20 | Notes model call and summary write, in the same task | 3,000 to 8,000 | 90,000 | `backend/utils/conversations/v3/models.py:37` |
| 21 | Row shown as done and published before memories and folders | 0 | | `backend/utils/conversations/v3/service.py:2813` |
| 22 | Held request wakes on the publish | 0 | 5,000 if the wake is lost | `backend/utils/conversations/v3/summary_wake.py:118`, `:23` |
| 23 | Detail read and one trip back | 90 | | `backend/routers/conversations.py:3929` |
| 24 | The answer upserts Home's row, then re-reads the list | 30 | | `app/lib/coordinators/provider_capture_external_actions.dart:174`, `app/lib/providers/conversations_v3_provider.dart:382` |

Client polls that carry the result when the held requests fail:

| Poll | Interval | Where |
|---|---:|---|
| Finished capture page | 5 s | `app/lib/pages/episodes/finished_capture_page.dart:25` |
| Home, until the server shows the conversation | 5 s for 3 min | `app/lib/pages/conversations/conversations_page.dart:318` |
| Home's open conversation | 15 s | `app/lib/providers/conversations_v3_provider.dart:64`, `:444` |
| Home after a capture event | at most every 10 s | `app/lib/pages/conversations/conversations_page.dart:340` |
| List refresh debounce | 500 ms | `app/lib/providers/conversation_provider.dart:818` |

Builder re-wakes that cover a lost End wake come after 15 s and 35 s
(`backend/utils/conversations/v3/manual_cuts.py:38`).

## macOS

The Mac app does not use the held request. After a recording stops:

| Hop | Can add | Where |
|---|---:|---|
| Retry a failed local session write | 250 ms, then 500 ms | `desktop/macos/Desktop/Sources/AppState/AppState+Transcription.swift:1075` |
| Calendar and identity context before finalize | 2 s | `desktop/macos/Desktop/Sources/ConversationFinalizationService.swift:241` |
| Finalization status polls: 0, 0.25, 0.5, 1, 2, 4 s, then 5, 15, 30, 60, 120 s | up to the next step | `desktop/macos/Desktop/Sources/ConversationFinalizationService.swift:1000`, `:1003` |
| Meeting-complete notice, coalesced | 250 ms | `desktop/macos/Desktop/Sources/ConversationFinalizationService.swift:1017` |

This traces the timers only. The Mac path was not simulated.

## Results

400 draws per row, one idle GPU lane (`--lanes N` for more). All three deliveries run over the same draws.

| Server / delivery | Titled card p50 / p95 | Stored summary p50 / p95 | Title delivery p50 / p95 |
|---|---:|---:|---:|
| as shipped / page poll | 11.42 / 17.37 s | 16.96 / 23.89 s | 2.78 / 4.92 s |
| as shipped / held requests | 8.9 / 13.85 s | 14.56 / 20.51 s | 0.12 / 0.12 s |
| as shipped / one stream | 8.9 / 13.85 s | 14.56 / 20.51 s | 0.12 / 0.12 s |
| direct / page poll | 6.06 / 8.65 s | 11.76 / 15.45 s | 2.48 / 4.76 s |
| direct / held requests | 3.75 / 4.38 s | 9.38 / 11.67 s | 0.12 / 0.12 s |
| direct / one stream | 3.75 / 4.38 s | 9.38 / 11.67 s | 0.12 / 0.12 s |

"Direct" removes hops 9 and 11 only. Nothing on this branch does that in the product.

## The stream prototype

`GET /v1/conversations/{id}/summary/wait` with `Accept: text/event-stream` answers with one stream
(`backend/utils/conversations/v3/finish_push.py`):

- `outline`: the conversation left live, or its title changed. `data` is the body the held request answers with.
- `summary`: the summary is stored or failed. The stream closes.
- `end`: `{"reason": "timeout" | "gone" | "refused" | "error"}`. The client goes back to its polls.

It reuses the publishes in `summary_wake` and re-reads the row every 5 s if a wake is lost. `OMI_FINISH_PUSH` (default
on) turns it off, and experiment `fast_end_feedback` must admit the account, as for the held request. No released
client asks for it, so merging it changes nothing a user sees.

#28811 (SCA-9360) streams notes sections on `summary/stream` and adds the direct GPU path. It is the larger change and
keeps ownership of both. This stream carries whole conversations only. If #28811 lands first, drop this one unless its
client wants the title step on the same connection.

## What to do next, in order

1. SCA-4434: trace a sample of production Ends against the hop table. It finds the seconds the timers do not explain,
   and how many GPU lanes are idle when a Finish arrives.
2. SCA-4434: measure the outline and notes calls on the user lane, then replace the assumed ranges.
3. SCA-9360: hand a sealed Finish straight to the GPU. It saves 1.2 to 5.2 s at the median, settle included, depending
   on idle lanes.
4. SCA-9360: stream notes, or start them before the outline ends. The stored summary needs it.
5. Start the held request at the tap when the app already knows the conversation, not after the End is answered.
