# 2026-12-25: keep what was proven when a packet match releases a phone's copy

- When `record_wal_packet_diff` answers `matched` in `enforce`, the upload's `sync_content_ledger` row now keeps
  `packet_match`: `capture_start` (epoch seconds), `file_seconds` and `matched_seconds`. No audio, text, hash or id is added.
- Why: the only record of a match was an INFO line, and production keeps about 10% of those, without a request trace. An
  audit on 2026-12-24/25 could tie 10 of 51 released uploads to their line, and had no matched length for the other 41.
- The decision itself does not change. A release proven by decoded sound carries no `packet_match`, and older rows stay
  valid without it. The rollover replay check is read-only and still writes nothing.
- The row expires with the ledger (`LEDGER_RETENTION_DAYS`) and is erased with the account.
