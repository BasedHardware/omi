Go Batch now records on a v3 source when released words landed and when the
server accepted their audio. The builder could not tell such words from a late
phone upload, so it announced talks that were late only because the server
held the audio.

- Session chunks of held audio may carry `hold_accepted_at`. Go refuses the
  field on any other audio. No sender sets it yet.
- The write that adds the words also sets `v3_released_words_landed_at` (equal
  to `v3_speech_landed_at`) and `v3_held_audio_accepted_at`, only when every
  new result comes from held audio with a known time and the builder has no
  untaken phone words. Later phone words move `v3_speech_landed_at` alone, so
  the two times differ and the conversation stays an ordinary one.
- No reader yet. Deploy workerd everywhere before a sender: an older workerd
  refuses the whole admission for a field it does not know.
