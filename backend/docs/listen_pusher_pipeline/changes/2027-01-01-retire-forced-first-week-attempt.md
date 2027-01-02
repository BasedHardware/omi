# The forced first-week attempt is deleted

The forced close of a new owner's open conversation (`FIRST_WEEK_FORCED_CLOSE_ENABLED`, SCA-4806) was
killed on 2026-12-20 (K-086). Every deploy configuration set it to `false`, so it never ran in production.
Its code, settings and metrics are gone.

Unchanged: the first-week summary guarantee and its close-out (SCA-4790,
`backend/services/first_week_summary_closeout.py`), and every other way a conversation ends.

Stored data: with the attempt never enabled, no row carries its `first_week_forced_policy` mark, so nothing
needs a migration. Two Go readers still check that field; they can go with a later Go cleanup.
