# Partial recording admission time

When a [partial finish](../record-seal-and-scheduling.md#partial-finishes-for-retained-recordings)
creates the first reservation, it now saves the admission time in `enqueued_at`.
The planner's zero could otherwise sort first and leave the census age unknown
for pending recordings, retired coordinators and the deep backlog.

Existing jobs retain their original clock, including any undated values.
The change takes effect with the writer release and needs no flag or migration.
The transaction tests in `backend/tests/unit/test_record_partial.py` cover new
and existing reservations.
