Released locked-park writers can reuse a live session across cuts. During
[sync admission](../sync-and-recovery.md), a session-only park upload can
follow ordinary batch intake when its earliest capture exceeds the seal,
finish, server audio end and every committed unit by more than the clock
tolerance. Dart ring positions can accompany the cut. The original record
remains a deletion source. Go pins keep their journal. Processing handoffs
keep their existing settlement path.

Watch `omi_record_wal_handoff_park_after_seal_total` for routing attempts,
including retries. Set `RECORD_WAL_PARK_AFTER_SEAL_ENABLED=false` on
backend-sync to stop the new route. See `tests/unit/test_sync_park_after_seal.py`.
