# A spoken question ends after 45 seconds

`/v2/voice-messages` waits at most 45 seconds for the words of a question (`VOICE_QUESTION_SECONDS` in `utils/chat.py`).
The wait covers the executor queue, staging, the speech check and recognition. The upload, decoding and the answer are
outside it. Before, the only limits were those of the recogniser clients, for Modulate 300 seconds for each read or write and
for Soniox 120 seconds for one call, while the app gives the whole reply 60 seconds. The end is the existing retryable
`stt_timeout` error frame.

**The sound stops with the question.** `StopSending` is a dispatch check that the abandoned worker still carries. It is asked
before each request that carries sound and before each piece of its body, at most 64 KiB, for Modulate, its language probe, Soniox
and Omi's own recognisers. Two steps that send no sound ask it too: the speech check (it comes after staging, so staging itself
may still run) and downloads with their retries. A request that waits for its answer keeps its worker until it ends.

**Soniox works as before.** A job that Soniox accepted is asked about to its end, or to the 120 seconds, also when its question is
over, because a job that still runs cannot be removed. The worker then removes the job and its file, as for every other call. The
45 seconds end when the recognition ends, before these removals (`recognition_ended`), so they take no time from the words.
A server that stops gives a worker without a question the usual few seconds (`finish_on_shutdown`) for them.

**The worker reads the clock itself.** A busy event loop runs its timer late. Words that were ready in time are kept, and no
sound leaves after the end, whatever the loop does.

**The minutes.** Nothing changes. They are charged before the question starts and given back once after any failure before the
words, the end of the 45 seconds included, for a recording of any length. Silence and a phone that leaves keep the charge.

No flag, setting or wire change. Tests: [the end](../../../tests/unit/test_voice_question_end.py),
[the minutes](../../../tests/unit/test_desktop_transcribe.py).
