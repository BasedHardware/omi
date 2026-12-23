# Plan a hidden conversation when speech ends (SCA-10535)

While someone records, speech, audio and the builder's own follow-ups each wake the conversation builder
about once a minute. When every live listen session of the owner hides the transcript, those passes redo the
same read, plan and write for a result that no session shows. The per-account `hidden_silence_planning`
rule removes them. It extends the [wake contract](../conversations-v3.md).

## Contract

- **Off, or any presence answer other than `hidden`** (visible, unknown, stale, unreadable): every write wakes
  the builder as before. Visible pacing is unchanged.
- **Hidden:** a write still commits its recording and `v3_pending` marker first. That marker stays the only
  durable obligation. The write then records the last speech time in one Redis hash per owner, and makes sure one
  named task (`-hidden-<second>`, payload `hidden_deadline: true`) exists for the silence deadline. The hash is
  a hint that expires. Losing it costs an ordinary wake, never data.
- **When the task fires** it checks presence and last speech before taking the builder lease. If speech
  continued it creates the task for the new deadline and stops, with no load or plan. If that task cannot be
  created, or presence is not `hidden`, it runs a full pass.
- **A full pass still runs** on real silence, End or Finish, the window cap, the transcript becoming visible,
  GET `/v1/conversations/live`, the first default Home page of GET `/v1/conversations`, and the detail of an
  open derived conversation while speech is pending.
- **Audio-only changes** on an open recording wait for the wake at its close.
- **Sweep:** skips an owner only while every stale recording is covered by a task that is not overdue. After
  the deadline plus a two-minute grace it wakes the owner, so a lost task is recovered.

## Readers that can see an open conversation later

These read stored conversations without asking the builder for a pass. The product owner decides on them
before the rule is activated.

- Developer API conversation list and detail, and MCP conversation tools.
- The integration API, whose default status filter includes open conversations.
- Conversation count, search, filtered lists and pages after the first.
- Web, macOS and Windows clients, and a second phone. Their Home request wakes the builder, but the result
  appears on their next read rather than the current one.
- Chat tools. Their default statuses leave out open conversations, so only a request that names them is affected.
- GET `/v1/conversations/live` right after hidden speech starts: no conversation until the first pass.
- Live title, live recap and live summary of an open conversation.
- The daily recap window and device-sync overlap checks, when they consult an open conversation.
- Finish sent without a conversation id before the first pass. It falls back to the recording.
- Any list served by the Go port, which does not make the request wake.

Live transcript streams, realtime app webhooks and finished conversations do not depend on these passes.

## Rollout and rollback

Default off, because the rule is absent from the flag store. **Activation needs the product owner's explicit
approval of the list above.** The registry row still needs that approval reference. Deploy every backend service
that writes conversations or serves builder tasks first: an older task handler ignores the new field and runs
a full pass, which is safe but saves nothing.

To turn it off, deactivate the `hidden_silence_planning` rule. The next write wakes the builder, and a task
already waiting runs a full pass.

Recording rotation, where enabled, closes a recording at each turn, and each close still wakes the builder.

## Proof

New path: `hidden_wait` is a wait moved without a pass, `committed` is a pass at a real deadline.

```promql
sum by (outcome) (increase(omi_conversations_v3_deliveries_total{name_class="hidden"}[1h]))
```

Fallback, expected near zero:

```promql
sum by (to_mode) (increase(omi_fallback_total{component="conversations_v3",from_mode="hidden_wait"}[1h]))
```

The [tests](../../../tests/unit/test_conversations_v3_hidden_wait.py) run a 60-minute hidden recording on both
settings: on makes no full pass during speech and one at silence, off makes one about every minute, and
both store the same conversation.
