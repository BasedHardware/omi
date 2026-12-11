# Request: one Python sweeper for speaker-learning jobs and voice-object intents

To: the coordinating thread (owner of `backend/utils/speaker_learning_jobs.py` and
`backend/database/speaker_learning_jobs.py`). From: `gp-44-speech-speakers`.
Blocks: gate S2-G2: `POST /v3/upload-audio`, `DELETE /v3/speech-profile/expand`,
`POST /v1/conversations/{conversation_id}/speakers/{speaker_id}/reject`, `POST /v1/speaker-tag-prompts/answer`,
`DELETE /v1/speaker-tag-prompts/ignored-voices/{conversation_id}/{speaker_id}`, and `cmd/pushd`'s `speakerLearner`.

This extends `conversations-write/requests/speaker-learning-dispatch.md`. Its answer
(`integration/answers/conversations-write-speaker-learning-dispatch.md`) is `Status: open` and prefers a Python sweeper
over the leased ledger. One sweeper should serve both units.

## What Go writes

All of these are written in the route's own `Fenced` transaction (DESIGN §3 B1):

1. **Learning jobs** in `users/{uid}/speaker_learning_jobs/{conversation_id}`, with the existing deterministic job ids.
2. **Conversation-scoped voice-object delete intents** in the same ledger document, as `gp-22` already asks.
3. **Profile-scoped intents** in `users/{uid}/voice_object_intents/{intent_id}`. Fields:
   - `kind`: `upload` or `delete`.
   - `bucket`, `path`, `generation`: the precondition for a delete; for an upload, the generation observed before the
     write.
   - `state`: `open`, `done` or `abandoned`.
   - `lease_until`, `created_at`.

## Ask

1. The sweeper claims due, unleased ledger jobs and intents under a lease. Duplicate delivery is a no-op.
2. **Delete intent:**
   - The sweeper acquires the account's legal-hold destructive gate. If a hold is active, the intent waits.
   - It deletes the object with `ifGenerationMatch`. `NotFound` counts as done.
   - It marks the intent `done`.
3. **Open `upload` intent older than 10 minutes.** The sweeper reads `account_deletions/{uid}` with `fresh=True`:
   - If the marker blocks, it deletes the object written after the intent's `generation` and marks the intent `done`.
   - Otherwise it marks the intent `abandoned` and leaves the object, whose embedding was committed first (DESIGN §3
     B1.3).
4. It runs on a leader lease with a stated Firestore read budget: one indexed query per pass on `state == 'open'`
   ordered by `created_at`, limit 200, every 60 s. The budget goes on the tracking issue before the first run.
5. Tests: DESIGN §7 cases 9, 10 and 12 on the emulator.

## Why

Go runs no work after its response (`conversations-write` D2), and it cannot run the VAD, embedding or STT
verification clients. Without a claimant, a committed job or intent waits for the next unrelated trigger on that
conversation, and an intent outside any conversation has no trigger at all.
