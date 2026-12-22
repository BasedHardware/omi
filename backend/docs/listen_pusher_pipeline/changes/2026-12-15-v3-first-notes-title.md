# Correct early titles when the first notes contradict them

An outline can lock a title before the full topic is clear. Generic title stability at persistence
could silently restore the earlier title even after the notes stage chose a supported correction.
[First-notes title correction](../conversations-v3.md#correcting-an-early-title-from-the-first-notes)
checks the replacement at both points and keeps the stored notes and Home projection consistent.

`CONVERSATIONS_V3_NOTES_RETITLE` defaults on. Disabling it affects future notes passes only.
`tests/unit/test_conversations_v3_retitle.py` covers the trigger and exclusions.
`tests/unit/test_summary_persistence.py` checks the committed title and Home projection together.
