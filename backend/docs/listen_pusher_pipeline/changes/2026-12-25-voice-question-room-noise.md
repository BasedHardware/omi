# Voice questions no longer answer room noise in a foreign language

A pendant button press with nothing said uploads a clip of room noise. Strict VAD can let it through, and the recognizer, which
detects the language itself, can return a stock word in an unrelated language. The phone sends no language, so nothing
compared that text with the user, and it was saved and answered as their question.

The voice-question stream now treats such a fragment as `no_speech`. The rule and its limits are in
[sync and recovery](../sync-and-recovery.md). Only `POST /v2/voice-messages` changes; dictation and desktop push-to-talk do not.

There is no second transcription in the user's language: Velma gets no hint for the languages Parakeet serves, English included, so
the repeat would be the same paid request. The provider's language label is not used either, because it is unreliable on one word.

Noise that comes back as Latin text ("Ja.", "Oui.") or as a longer stock phrase ("ありがとうございます。") is still answered. A real
one-word question in a language the account shows no sign of gets "try again". No flag and no new metric: the stream already counts
`expected_silence`, one log line without text marks each fragment, and a failed lookup uses the shared fallback counter.
