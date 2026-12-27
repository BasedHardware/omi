# Count people with any refusal aged one to seven days

An older file can hide a more recent refusal in the oldest-file buckets. The
[hourly census](../../runbooks/batch-stuck-census.md#people-with-stuck-recordings)
now checks each file in the existing Redis pass and exports one separate gauge.
It uses the existing `BATCH_CENSUS_EXPORT_ENABLED` switch and GMP sync filter.
Upload handling, storage and held counts are unchanged.

[Synthetic tests](../../../tests/unit/test_stuck_people.py) cover the age boundaries,
overlapping files and symptoms, incomplete reads and query counts.
