# Reading ordinary speech after a manual merge

[Manual merge](../conversation-lifecycle.md#manual-merge-and-live-audio) keeps the original time bounds of
recording-free parts across repeated merges. Only a confirmed ordinary span can add coverage to a card that
also has recording claims. Detail, shared links and export check the account hold and original source rows
and deletion markers at read time. No flag or backfill. A second merge can label the stored spans of a
first-generation ordinary merge with no v3 fields. Other untyped parts remain unclaimed. A live neighbour's
claim prevents a new grant. The existing owner treatment of live neighbours and uncertain recordings remains unchanged.

`omi_conversation_merge_hidden_speech_total{reason}` counts withheld parts on reads. It contains no ids.
[Reader tests](../../../tests/unit/test_merged_speech.py) and the
[loopback merge test](../../../tests/integration/test_merged_speech_firestore.py) cover the boundary.
