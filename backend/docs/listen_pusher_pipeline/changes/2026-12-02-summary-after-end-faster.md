# Summary after End: shown while it is written, measured step by step

Two experiments, each a per-account flag store rule, default off: `summary_as_written` (backend and mobile app)
and `busy_task_retry_answer` (backend). A third, `parallel_speaker_evidence`, has its own note
(`2026-12-02-parallel-speaker-evidence.md`). New measurements need no rule.

Timed Ends on an account with every earlier End experiment on put the summary on the server 6 to 30 seconds
after the tap. The largest shares were the speaker step that runs right before the summary model call, the model
call itself, and, on the phone, the time between the stored text and the screen. The steps inside the summary
pass had no series of their own, so their split was a residual.

## `summary_as_written`: the text reaches an open page while the builder writes it

The summary of a conversation its user ended is written by the builder task (`service._process`). Its model call
returned whole, and a client that had the conversation open asked `GET /v1/conversations/{id}/summary/stream`,
was refused with 409 (the builder holds the summary lease) and polled the conversation. The foreground stream and
the app's section rendering already existed; the builder simply never fed them.

- **Builder.** For a conversation its user ended (not backfilled), the pass enters the notes mode with an `emit`
  callback, which is all `models.notes_client` needs to make the call a streaming one and report each finished
  section (`SectionEvents`, the callback the foreground stream uses). Each section is appended to a Redis list for
  that conversation, the feed (`utils/conversations/v3/summary_feed.py`): `g:<pass>` when the pass begins (before
  it claims the row), `s:<markdown>` per section, `e:stored` after the stored write of the summary and any early
  done write enabled by `fast_end_feedback`, or `e:failed` when the pass ends without storing. The list lives ten minutes; a channel carries a
  wake per entry. A row under a native manual binding gets a feed without sections, as the foreground stream
  withholds them too. Every other summary keeps the whole model call.
- **Stream route.** When `summary.prepare` meets another writer, `summary.follow_writer` answers in place of the
  409: with a feed, the request follows it (sections in the existing `data:` framing, a heartbeat line each
  second with nothing new, then the ordinary `done:` frame built from the row as it stands); with no feed but the
  summary of the pass in flight already stored (`summary_feed.text_stored`), `done:` at once; otherwise the 409
  stands. A follower starts at the newest pass in the list, sends a section once, re-reads the row every five
  seconds so a feed that lost its end still finishes, stops relaying text when a second pass begins (its sections
  would land after the first pass's), and after 150 seconds, inside the app's limit for one stream, answers the
  frame the app reads as a 409 (`summary_in_progress`), so the page polls and keeps the sections it has.
- **Stored state.** Unchanged. Only a complete, fenced result is stored, by the same writes at the same moments.
  Text shown from a pass that then fails is replaced by what the next pass stores, as with the foreground stream.
- **App** (same rule, read from `GET /v1/flags`). The released page already renders streamed sections and the
  `done:` frame, so the server half needs no new build. The app half adds three things. An End whose answer
  names no conversation (the server writes that conversation right after answering) started no summary wait and
  was found by Home's 15-second re-read; the app now looks for the conversation that carries the End's instant,
  with at most two bounded list reads 1.5 and 4 seconds after the answer, and starts the usual waits for it
  (`app/lib/providers/stored_end_summary_seek.dart`). A conversation whose summary is being rewritten keeps its
  stored summary on screen under the writing line instead of a skeleton. And an older answer that says writing
  no longer replaces a newer one that says done on the open page: detail reads were ordered only among
  themselves, so a slow read sent before the summary landed could put the page back and restart its stream
  (`app/lib/pages/conversation_detail/summary_order_guard.dart`).
- **Cost.** Per streamed summary: three Redis commands per section and per marker, on a key that expires. Per
  followed request: one list read per second while it waits and one row read every five seconds, against the
  detail read every two seconds the 409 path makes. The model call carries the same tokens.

If Redis is unavailable at open, the stream returns the existing 409 while text is pending. An established
follower rechecks the row when it loses Redis. A follower checks the writer lease once before replaying sections.

## `busy_task_retry_answer`: a busy task is retried without slowing its queue

A summary task handed off while the End's own task still holds the conversation's summary lease, and a user-lane
wake that meets a busy owner, were answered `503 Owner busy; retry`. Cloud Tasks reads a fast 503 as an
overloaded target and slows the whole queue, and `conversations-v3-user` is shared by every account whose stages
are split: about half of that queue's attempts on the sampled day were such answers, each followed by a pause of
the queue. Under the rule the same deliveries are answered with the expected-retry contract task targets already
use elsewhere in this router (`utils/workers/retry.py`: 409, `{"status": "retry", "reason": "locked"}`). The
task, its retries and what it does when delivered again are unchanged. Memory tasks follow the same rule.
`omi_conversations_v3_task_busy_total{task,answer}` counts both arms.

Not changed: which tasks are created. A summary task created while the End's task holds the lease is sometimes
redundant and sometimes the rewrite the End's task cannot do itself; telling them apart at creation needs the
lease state and saves one cheap delivery, so it was left out.

## Measurements (no rule)

- `omi_conversations_v3_summary_step_seconds{end,step}` (`utils/conversations/v3/summary_timing.py`): one
  summary pass by step, `pass_timing` one level down. Steps: `begin`, `tail`, `context`, `speaker_evidence`
  (per-unit audio reads and voice-vector requests), `speaker_final_pass` (the whole-conversation speaker pass,
  when the account has one), `people`, `notes`, `persist`, `shown`, `folder`, `apps`, `effects`, `settle`, `tail_work`; sums `total`, `to_text` (start to the
  stored text) and `after_text` (the stored text to the end of the pass, the time the pass still holds the
  summary lease). A pass of ten seconds or more writes one `event=v3_summary_timing` line.
- `omi_conversations_v3_summary_early_show_total{outcome}`: whether a stored summary was shown as done before
  the rest of its pass (`shown`, `not_shown`, `error`), under `fast_end_feedback`.
- `omi_conversations_v3_end_to_title_seconds{path}`: a user End to the first stored title of its conversation,
  written by the builder commit (`outline`) or by the summary (`summary`).
- `omi_conversations_v3_summary_wait_seconds{until,result,by}`: how long a summary wait was held and what ended
  it (`first_read`, `wake`, `recheck`, `expired`), which tells a working wake from a wait that only its timed
  re-read ends.
- `omi_conversations_v3_ended_back_to_transcribing_total{was}`: builder plans that put an ended conversation
  already shown as writing or done back to transcribing because a source recording still has transcription
  pending. One timed End showed the page restarting its stream after the summary was stored; this counts the one
  server-side cause the code allows.
- `omi_conversations_v3_summary_feed_passes_total{outcome}`, `..._summary_feed_sections_total`,
  `..._summary_follows_total{outcome}` and `..._summary_follow_sections`: the experiment above.

The series emitted by the sync services are on their scrape allow-lists
(`deploy/cloud_run_gmp_sync.yaml`, `deploy/cloud_run_gmp_backend_sync.yaml`); the backend service keeps every
`omi_` series.

## Left out

- **The summary before the outline.** The outline decides where the ended conversation is cut and whether it is
  a conversation at all (media and background get no summary), so a summary started before it could describe a
  span the plan then changes. The rest of the pass before the summary is under a second.
- **The work after the stored text.** The pass still holds the summary lease through folder assignment and
  summary apps. Moving that work to its own stage, as memory extraction was, is a larger change; `after_text`
  now measures it.

## Evidence

- `tests/unit/test_reliability_experiment_summary_as_written.py`, `test_conversations_v3_summary_timing.py`,
  `test_reliability_experiment_busy_task_retry_answer.py`.
- `tests/integration/test_summary_as_written_firestore.py`: on a Firestore emulator, the real summary stage and
  the real stream route for two accounts, baseline against the experiment. The baseline request is refused while
  the model writes and again while the pass runs its derived effects; the experiment's request gets each section
  as it is written and the stored summary; both accounts end with the same document.
- Pipeline lab: `scenario compare --arms scenario/fixtures/arms/summary_speed.json` over every committed
  scenario, with the streamed model call going through the lab's gateway stand-in.
