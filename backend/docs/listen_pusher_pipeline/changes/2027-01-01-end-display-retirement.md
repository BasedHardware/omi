# Finish and live preview after the rollback

The mobile rollouts `end_checkpoint`, `vendor_recognizer_on_opened_app` and
`live_words_cascade` are retired. Keep their store rules inactive for installed builds.
No server or app rollout is required to select the existing default behavior.

- Finish still sends the tap time. With `end_open_conversation`, it also seals the open
  phone file and sends the End time. No packet wait, batch upload tag or live draft is added.
- Local recognition takes precedence. The visible transcript can request the existing
  display-only fallback, subject to the same eligibility checks and usage limits.
  Opening the app alone does not start a vendor stream or seal the file.
- The server still handles [released checkpoint clients](../conversation-lifecycle.md#end-checkpoint).
  A legacy display control message has no effect. A Finish body with `live_tail` still
  qualifies as Finish, but the server ignores that field. Titles and notes use stored speech.
  [Legacy End records](../conversation-lifecycle.md#conversation-ownership-after-end)
  still accept late transcript segments.

## Legacy display cleanup

After a live commit the builder removes only `live_tail` and `live_tail_words` when the
conversation was deleted or stored speech covers the draft. If the conversation lacks `v3_end_words_until`,
it compares the draft's word times with the stored transcript. No draft enters the summary.

The enabled [transcript cleanup job](../conversations-v3.md#transcript-cleanup) also
expires up to 50 drafts older than one day per run. It runs even for accounts with
no further activity after summary or deletion. The full recovery job stays paused.
The original writer stored the encrypted words and
their count together. The collection group index on `at` and `live_tail_words` skips
ordinary cuts and includes count-only remnants. Once cleared, a cut drops out of this
query. The job reads only timestamps and preserves the cut, conversation and raw audio.

Verify the generated index is ready before release. Watch
`omi_conversations_v3_sweep_steps_total{phase="end_drafts",outcome="failed"}` for
scan errors, timeouts and failed updates. Remaining drafts are eligible on the next
run. Keep the cleanup and index until legacy fields have drained and no writer can
recreate them.

The old checkpoint wire contract can be removed only after supported clients and pending
uploads no longer use it. This change leaves raw audio, upload retention and firmware alone.
