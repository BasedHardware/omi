# Person labels on recordings

With [vector enrolment](../speakers.md#explicit-tags-teach-retained-speaker-voices) enabled,
person labels on retained recordings now reach verified audio teaching. The product reader
previously hid the recording and the job settled as deleted. Quarantined rows remain excluded.

Recording jobs skip cached vectors so the audio worker can select surviving speech and
recheck deletion before sending audio and saving the sample. Ordinary conversations still
try vector enrolment first. No flag or rollout change.

The [Firestore tests](../../../tests/integration/test_voice_recording_firestore.py) check
the stored sample and job outcome after a label spans two conversations and one is deleted.
