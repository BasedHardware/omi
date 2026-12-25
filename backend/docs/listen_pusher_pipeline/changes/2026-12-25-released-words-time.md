Go Batch now records on a v3 source when released words landed and when the
server had their audio. The builder could not tell such words from a late
phone upload, so it announced talks that were late only because the server
kept the audio waiting.

- The `X-Omi-Session-Capture` header may carry `hold_accepted_at`. Go stores it
  on chunks of held audio only and refuses it in the body. A value that is not
  a time is dropped and the audio is accepted. No sender sets it yet.
- The write that adds the words also sets `v3_released_words_landed_at` (equal
  to `v3_speech_landed_at`) and `v3_held_audio_accepted_at`, only when every
  new result comes from held audio with a known time, or from an upload that
  waited in workerd for more than a day, such as one parked until its owner
  pays. That upload counts from when workerd first received it.
- `v3_held_audio_accepted_at` is never older than the words the conversation
  already had: the time those landed, or their own accepted time if they were
  released words too. Fresh phone words therefore keep the conversation an
  ordinary one when an old file joins it.
- Later phone words move `v3_speech_landed_at` alone, so the two times differ
  and the conversation stays an ordinary one.
- No reader yet. A workerd built before this ignores the time, so the sender may
  deploy first and either side may roll back: the conversation is ordinary then.
