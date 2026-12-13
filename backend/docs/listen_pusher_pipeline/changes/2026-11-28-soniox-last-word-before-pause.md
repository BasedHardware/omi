# Soniox: the last word before a pause is delivered without waiting for the next sentence

Contract: the Soniox token-boundary paragraph in
[listen_pusher_pipeline.mdx](../../listen_pusher_pipeline.mdx) ("Soniox streams final token deltas...").

## What was wrong

`SafeSonioxSocket` retains the last word of each batch of final tokens until something proves
the word is whole, because a batch can end mid-word (`Th`, `urs` final while `d`, `ay.` are still
non-final). The only proofs were in later final tokens: whitespace, a speaker change, a three
second gap, or the end marker. Before a pause the next final token is the speaker's next
sentence, so the last word of a sentence reached the transcript only when the next sentence's
first final batch arrived, and never if nobody spoke again before the stream closed.

## Change

`_release_finished_word` runs after each response's tokens are handled and delivers the retained
word when the response itself shows it is whole:

- the first non-final spoken token of the response starts with whitespace (the non-final tokens
  are what follows the finals, so the word has ended); or
- no spoken text is left non-final and `total_audio_proc_ms` is at least one second
  (`WORD_SETTLED_SECONDS`) past the word's end.

A non-final token without leading whitespace keeps the word retained, as before. Translation
tokens are ignored. No flag: this is the adapter every Soniox stream uses (live transcription and
the display-only live-words stream). Segment text, times and speakers are unchanged; only the
moment a word is delivered moves earlier.

## Evidence

- `tests/unit/test_soniox_token_boundaries.py`: the word split across two final batches is
  delivered when the next non-final word starts; a non-final translation does not end it; the last
  word is delivered once processed audio is one second past it with nothing non-final.
- Local stack, a synthetic speech clip streamed through `process_audio_soniox`: last words before
  a pause arrived about two seconds earlier, and the clip's final word arrived without further
  speech.

Not covered: the word can still trail its neighbours by one final batch, and all final text
remains several seconds behind speech; that is the provider's final-token cadence.
