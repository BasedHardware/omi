# Keep saved names on intact merged transcripts

After a merge, a gap between claims could strip names from every returned line
even though the saved transcript still had them. The [owner detail rule](../speakers.md#speaker-ids-on-merged-conversation-detail)
preserves the two stored speaker identifiers when all lines pass disclosure checks.
The change takes effect on backend rollout without a flag or data migration.
Reverting it changes subsequent reads and leaves saved assignments intact.

The [emulator regression](../../../tests/integration/test_merge_speaker_detail_firestore.py)
follows two named speakers through the recording split, app merge and detail read.
[Boundary tests](../../../tests/unit/test_cut_card_rebuild.py) cover deleted intervals,
incomplete transcripts and external readers.
