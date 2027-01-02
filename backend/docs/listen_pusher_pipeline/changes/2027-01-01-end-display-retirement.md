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
  still accept late transcript segments. When stored speech covers a legacy End, the builder
  clears its encrypted display words and count. Its existing bounded cut scan also expires
  drafts older than one day on the rows it encounters. Neither action removes the End itself.

The old checkpoint wire contract can be removed only after supported clients and pending
uploads no longer use it. This change leaves raw audio, upload retention and firmware alone.
