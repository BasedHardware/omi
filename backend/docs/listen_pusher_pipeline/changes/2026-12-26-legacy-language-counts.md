# Keep learned language hints across mixed-case sessions

The [live language profile](../observability.md) now trims and lowercases stored
language codes before combining counts for the same code. A single mixed-case
session could otherwise leave fewer than three usable sessions and suppress
all learned hints. The count cap, session window and existing
`STT_LEARNED_LANGUAGE_PROFILE` gate stay unchanged. No backfill is required.

The [profile tests](../../../tests/unit/test_live_language_profile_database.py)
exercise a three-session history and the combined count cap.
