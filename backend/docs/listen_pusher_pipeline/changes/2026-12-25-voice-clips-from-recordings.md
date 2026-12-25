# Voice clips read a conversation's sound where playback reads it

A conversation cut from a longer recording keeps no audio chunks under its own id: its `audio_files` name the
recording and its `recording_pieces` name the stretch. Playback follows that. The code that cuts voice clips
looked under the conversation id, found nothing and gave up. For these conversations "Who is this?" had no clip
to play, answering "Me" stored no sample, and naming a person taught nothing (`missing_blob`, `uncovered_audio`).

`utils/speaker_audio.py::speaker_clip_source` now decides where a clip is read. For such a conversation it asks
`utils/conversations/v3/audio.py::clip_source`, which runs the same per-piece code as `playback_snapshot`: the
same owner, claim, lock, storage and deletion checks. All other conversations read their own chunks, as before.

A wrong clip would teach a stranger's voice, so a clip is cut only when:

- the whole window lies inside sound this conversation owns, after deletions. One recording can hold several talks;
- exactly one recording holds that moment. When two devices recorded it, there is no clip;
- the clip's transcript still matches the words, as before.

Changed callers: clips and samples of the speaker questions (`speaker_tag_prompts/clips.py`), naming a person
(`speaker_identification.py::extract_speaker_samples`) and the text search for a moved clip, which is off by default
(`teaching_placement.py`). It also no longer searches past the conversation's own stretch.

Unchanged: matching voices from stored audio (`speaker_resolution.py`, `speaker_sync_store.py`) still reads by
conversation id. Conversations cut from recordings normally take their vectors from the batch result, and reading
their audio there would add voice computations. The Go services cut no voice clips.

No flag. The limits stay: 32 downloads, 64 MiB and 30 s per teaching attempt, four checked clips and 8 s per question
list, and a cached verdict per clip. A clip of such a conversation adds a few row reads and one listing.

Watch `omi_speaker_clip_coverage_total`: `missing_blob` should fall and `complete` rise; `source_unavailable` counts
refused windows. To undo it, revert the change. Contract: [speakers](../speakers.md).

Checked by `tests/unit/test_v3_speaker_clip_source.py`: one recording with two talks and two voices, two recordings
of one talk, deleted, locked, storage off, unclaimed and older conversations.
