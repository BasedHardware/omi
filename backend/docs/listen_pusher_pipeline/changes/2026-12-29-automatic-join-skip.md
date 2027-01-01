# Skip partly removed conversations in automatic joins

[Smart merge](../conversation-lifecycle.md) keeps each conversation separate if either has removed
or pending parts. It checks the nearest candidate in place and checks both rows again at commit.
Missing, null and empty lists are eligible. Context summaries follow the same rule.

The same policy applies before and after notes. A bounded batch reads range fields from earlier
parts. An owed refresh waits if either conversation lists an earlier part that is missing, marked
for removal or beyond the ancestry limit. After a refresh, the donor is checked again. With
flattening off, survivors with missing or over-limit earlier parts now stay separate.
There is no new switch. The existing decision counter records skips as `removed_parts_offer` or `removed_parts_write`.
See the [unit cases](../../../tests/unit/test_smart_merge_removed_parts.py) and
[Firestore cases](../../../tests/integration/test_smart_merge_removed_parts_emulator.py).
