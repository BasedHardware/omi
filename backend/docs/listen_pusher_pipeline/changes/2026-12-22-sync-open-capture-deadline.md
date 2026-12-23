# Sync speech waits on an open capture once (SCA-6640)

**Why.** The enrichment outbox polled every obligation that waited on an open live row (30 s bridge
polls, 120 s owner polls, hourly past 6 h) until the 72 h age gate parked it without notes. In a
2026-12-22 read-only sample more than 90% of those rows were Conversations v3 recordings. A recording is
the card builder's hidden input: it is never summarized, and recovery refuses to finalize it.

**Now.**
- An open `recording` row owes no summary: its obligation wakes the v3 builder and settles.
- A donor bridged to a live target defers once, to the bridge's 600 s deadline. The target's completion
  wakes it. Past the deadline it waits only while the target holds a recording lease or finalization job;
  otherwise the donor is processed on its own.
- A legacy open row with sync speech is offered to SERVER_RECOVERY after one window and parked
  recoverably if that refuses.
- New content reopens a parked obligation. A live wait older than 48 h is parked, not backfilled.
- The progressive-backoff switch `ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF` and the live-capture
  poll ladder are deleted. `redirect_unresolved` and `conversation_missing` are unchanged.

A target that finishes after its donor was processed absorbs it only through the existing contained-donor
merge switch, which is off.
