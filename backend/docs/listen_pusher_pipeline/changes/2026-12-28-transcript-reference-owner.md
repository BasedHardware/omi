# Transcript references name their own conversation

Python conversation writers check the destination against the lake key or multipart manifest before accepting stored transcript data. A mismatch or unreadable reference aborts the write and increments `omi_transcript_reference_refusals_total` by writer and kind. No flag or storage format changes.

[Codec tests](../../../tests/unit/test_transcript_reference_owner.py) and [Firestore transaction tests](../../../tests/integration/test_transcript_reference_owner_firestore.py) cover the check.
