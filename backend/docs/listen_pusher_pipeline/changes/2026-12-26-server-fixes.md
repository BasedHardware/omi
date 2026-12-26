# Server fixes of 26 December

One pull request with separate fixes. Each section is one of them.

## Do not say at connect that the minutes are gone when nobody could read them

When a listen session opens for a Plus account without managed minutes, the server sends
`freemium_threshold_reached` with `remaining_seconds: 0` and a push notification. A balance that could not be
read (`allowance_unavailable`, `usage_invalid`) looked the same as a used-up one.

| Server sends | Released macOS app |
|---|---|
| the event, with any `remaining_seconds` | shows the usage popup, stops recording and screen capture, and stays stopped for at least 10 minutes; only a user with their own keys is spared |
| nothing | goes on recording |

The event and the notification are now withheld at connect while the balance is unread, for every client.
Funding does not change: the session still opens without managed minutes and the usage refresh reads the balance
again about a minute later. If it was used up after all, that refresh sends the event.

The Go listen service sends no such event, so it has nothing to change here.

## `POST /v1/conversations/from-segments` sends an on-device Mac recording to the realtime sinks

A Mac recording transcribed on the device never opens a listen stream, so the `realtime_transcript` webhook
and `transcript_processed` apps received nothing for it. After the transcript is stored,
`realtime_webhooks.dispatch_uploaded_transcript` sends its segments once, whole, over the batch dispatcher.

- One Redis claim per conversation (`batch_rt_webhook:upload:<id>:0`): a resent upload sends nothing.
- Sent only when `client_session_id` starts with `macos-local-`, the name the Mac app gives a session that never had
  a live id. Any other upload may hold words a live socket already delivered: a Mac cloud session uploads under its
  live id, and Windows names screen recordings and rescued live sessions alike (`local-<uuid>`).
- Recordings that ended over two hours ago are skipped. An upload whose process dies before the send is never sent.
- `BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED` turns this off too. Outcomes share the batch counter.

## Audio apps and webhooks receive the end of a recording

Live audio for audio-streaming apps and for a user's own audio webhook is sent when a full interval has built up.
What was left when the socket closed was dropped, and a recording shorter than the interval sent nothing.

`finish_receive` (`routers/pusher.py`) now queues both leftover buffers once, before the audio consumer drains. The
last chunk is shorter than the others and carries the same conversation and sample-rate fields. The Go pusher does
the same in `Session.FlushAudio` (`backend-go/internal/pushd/session.go`).

The audio stays best effort: a full queue or a send past the drain deadline still drops it.

## Speech that arrives while a merge empties its sources

A manual merge copies its sources, writes the merged conversation, then seals the sources
(`transcript_corrections_moved_to`) before it removes them. Speech that reached a sealed source was
written there and removed with it. Python sync assignment and Go live publication now treat a sealed
source as already merged: Python writes the words to the merged conversation, and Go opens a
successor for them, as both did once the source had gone. An upload that replaces a recording's own
row still waits for the merge, then retries.

Workers from before this change can still write to a sealed source until they have drained.

## A device-sync copy no longer shows beside the live lines it repeats

A pendant's safety copy that lands on its live row is stored whole. The v3 projection hides what it repeats
(`sync_repeats.hide`), but an app that predates v3 reads the stored row and showed the speech twice.

- `sync_repeats.as_served` applies the same rule when `GET /v1/conversations/{id}` and `GET /v1/conversations`
  answer with a row that is not a v3 conversation. Nothing stored changes. Shown lines keep their id and times.
- The same view answers `GET …/recording-speakers` (the phone fills its transcript from it), conversation search and
  its quotes, the title and star answers, and the shared page. Browsing by speaker
  without a query does not use it yet. Renames and other writes still read the stored lines.
- The Go detail route hands such a row to Python where its detail handoff is on, with no query or only
  `include_discarded` (which the Mac app names on its main reads) and `source`. Without the handoff, and on the Go
  list, the row is served as stored.
- `CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE=off` turns this off too.

## Do not send the low-minutes event to macOS before the minutes are gone

`freemium_threshold_reached` is a warning sent at 180 seconds or less. Released macOS apps ignore
`remaining_seconds` and stop recording and screen capture when it arrives. The listen session now sends it
to `X-App-Platform: macos` only when nothing is left. Other clients still get the early warning.

The Mac also ignores `stt_cap_live_held`, so until that event arrives it goes on recording without live words.
For macOS the usage check now runs within 5 seconds of the live balance reaching 0, not at the next full
minute, and the event is sent once. A balance that could not be read is not sent as "nothing left".

`/v4/web/listen` no longer sends `auth_response {success: false}` before a retryable 1013 close. The browser
treats that message as a final sign-in refusal and drops the audio it is holding; on the close alone it
reconnects and sends it.

## A merge whose notes fail keeps its sources

When the notes step of a user merge raised, the merge logged it, marked the merged conversation completed and went on
to delete the sources, so the user was left with one empty conversation. The step now fails the merge while no source
has been touched. The existing failure handling removes the half-made target and gives the sources back: directly, or
through the durable merge job's recovery, which now runs at once instead of when the job's lease expires. Removing a
half-made target also removes the tasks it had already saved. No flag or environment change.

Evidence: `tests/unit/test_merge_created_webhook.py`,
`tests/unit/test_merge_source_delete_cancels_task_reminders.py`.

## Re-recording a voice profile works again on apps before 1.0.552

Apps before 1.0.552 take the questions for a voice profile from the server and connect with `onboarding=enabled`
only. An account that has finished onboarding is refused onboarding provenance, and the redo path was tried only
with the later `speech_profile_redo` hint. Those apps therefore showed a blank question at 0% and never finished.

When the gate refuses a connection without the hint, the runtime now looks for the stored speech profile, the same
proof the hint asks for. The redo stays untagged as onboarding. A finished account with no stored profile is still
refused.

Contract: [`../live-listen.md`](../live-listen.md#speech-profile-onboarding-handshake).

## An upload's language comes from its speech, not from a quiet start

An unsampled upload classified as `multi` was probed on its first 30 seconds. When those are nearly silent the
probe answers `ja`, `nb` or similar. The whole unit then goes to the multilingual vendor, which writes invented lines
over the quiet part, and the answer sticks to the rest of the conversation.

Batch intake now probes the first 30 s of strict-VAD speech, as a sampled upload already does. The scan reads a minute
at a time and stops at 30 s of speech or at `SAMPLE_SCAN_SECONDS`.

- Less than 1 s of speech (`SPEECH_FLOOR_SECONDS`) names no language. The conversation's or the person's own language
  is used when Parakeet serves it. Otherwise the whole unit is probed as before, and that answer is not remembered for
  the conversation.
- An unsure answer about real speech still goes to the multilingual vendor: these are people known to speak a language
  Parakeet cannot serve.
- A failed speech check probes the whole unit as before and counts as a `sync_dispatch` fallback (`vad_failed`).
- While the vendor's LID is down, the whole unit is asked as well, as before. The worker accepts a self-hosted answer
  only about the unit's own first 30 s, so an answer about the packed speech would be refused as an unsupported
  language. An answer that is not safe for Parakeet is frozen as unknown and takes the multilingual route.

Only the language changes. The recording is stored, admitted and shown exactly as before, and nothing is closed as
silent by this. Uploads that inherit a language, and owners whose batch intake runs in Go, never reach this probe.

## Keep the first words when Soniox is full

With the key in the connection header, Soniox counts a live connection about one second after it opens
([their guide](https://docs.soniox.com/guides/authentication/migrate-websocket-authentication)). Over the limit it then
sends a 429 and closes. By that time it has accepted about a second of speech. The session already moved to the next
provider, but without the replay ring that speech never reached it and was missing from live text.

The paced live tail (`ReplayTailSocket`) now keeps what it writes in the first three seconds of a Soniox connection,
idle reopens included. If a 429 ends the connection before any text came out of it, the next provider gets that audio
first, at its original capture time. If text had already come out, nothing is sent again, so words cannot repeat.
No connection waits longer. A late 429 was already a temporary limit: the reason stays `provider_rate_limited`, the
Soniox circuit stays closed and there is no account bench.

Not covered:

- a recording that ends inside that first second: teardown never opens another provider;
- sessions with `STT_FAILOVER_RECOVERY_ENABLED=false`, which have no paced tail;
- multi-channel sessions, which do not change provider.

See `tests/unit/test_soniox_late_rate_limit.py`.

## 2026-12-25 — An unanswered memory call stays owed

When the memory provider did not answer, a settled conversation was marked finished with no memories.
`utils/conversations/lazy_enrichment.py` now keeps the outbox row armed for them, on the lazy and the eager path.

**Limits.** 8 memory calls for the same words, over about 19 hours, and 40 in a conversation's whole life; the same
two limits hold separately for the automatic summary app. A call is counted before it is made, on the exact row that
was read. The end of the limit is stored as `given_up`, never as `done`.
A summary app call that failed is still not tried again, as before; its limits only bound a worker that dies.

**State.** `demand_memories` and `demand_app` on the conversation row. While memories are owed, no finished mark
(`demand_enrichment_applied_hash`, `go_eager_applied_revision`) is written.

**Rollout.** A worker on the previous release can still take a retry during an outage and call it finished. To rule
that out, pause the queues that deliver enrichment, move all traffic to the new revision, then resume.

## Speech without spaces keeps its language and its memories

Thai, Chinese and Japanese put no spaces between words, so a rule that splits on spaces hears one word in a whole sentence.

- **Recording language.** A Modulate recording (`utils/stt/pre_recorded.py`, Go `adapters/speech`) takes the language whose
  unspaced speech has ten letters or more and over half the speech time (`word_floor.main_unspaced_language`). Every
  other recording votes as before.
- **Memory floor.** `l1_admission` counts words with `v3/word_floor.text_word_count` instead of its own counter.

Lao, Khmer, Burmese and Tibetan are not supported yet: their texts are in the set, marked `supported: false`, with the
whitespace count they have today.

No flag. Evidence: `tests/unit/test_language_text_rules.py` and Go `platform/scriptwords`, which read the same 300
invented texts.

## A voice note with almost no speech no longer shows an invented subtitle credit

A clatter, a tap or a cat can put one to three windows (0.1 s) of "speech" in a voice note. The note then went to a
recognizer, and the any-language model answers near-silence with subtitle credits and video sign-offs. The composer
filled with them.

`utils/chat.py` now treats the answer as silence when the whole text is such a line (the patterns of
`utils/stt/credit_lines.py`) and the strict speech check found less than 0.1 s: nobody can say one in that
time. Every app shows its existing "didn't catch that" state, nothing is sent to chat and no allowance is used. It
applies to uploaded notes, desktop push-to-talk and messaging voice notes. Live push-to-talk sends audio as it
arrives and is unchanged.

There is deliberately no minimum length. A real "stop" in a loud kitchen is one window long too, a 1.0 s floor loses
nearly every one-word answer, and neither loudness nor a second recognizer separated the two without losing real
words. Other invented words in such a clip therefore still come through. `python -m testing.short_voice` prints the
measured set.

## Translate short lines that never got a full stop

Live translation puts off a foreign line that has no sentence end and fewer than 12 words, because more words may
follow. Nothing looked at that line again, so it stayed untranslated on the live screen.

The coordinator (`utils/translation_coordinator.py`) now sends lines still waiting when a segment from another speaker
arrives, and when the session flushes at its end. The language check is unchanged: a line that is not confidently
foreign is still left alone. No flag, setting, wire or payload change.
