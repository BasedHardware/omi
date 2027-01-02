# 2026-12-27: a packet check that ran out of time runs once more with more of it

- `record_wal_packet_diff` gives one check 5 s. A long record has 25 to 48 MB of manifests. If the packs near the file do
  not prove it, all of them are read, and that takes longer than 5 s. The answer was `timed_out`, a 503 "later", at every
  try and for ever: the file could be on the server in full and the phone was never told.
- After `timed_out` the same check now starts again with 20 s. It reads the owner, the consent, the record and the packs anew,
  within the same limits of bytes and objects, and its match is worth what a match in the first 5 s is.
- One long check runs at a time in each instance, in a slot of its own. Short checks do not wait for it. If the slot is
  taken, the answer is "later", as for any busy check.
- Only the check that answers the phone gets the second run. The one that only counts (`shadow`) does not.
- A miss after a long check stays "later" (503), also for a capture that is long past. Before, such a file had never had a
  check that ended, and the first one that does must not turn into the final refusal (409) that an old capture gets for a
  miss. So it writes no memo, and an unready recovery does not refuse it either. A record that can be recovered still takes
  the original, as after any miss.
- A read that the limit cuts off can raise the error of its own library. That counted as `check_failed`; it is `timed_out` now
  and gets the second run too. An answer about the owner or the consent stays what it is, also after the limit.
- The log line has `limit_s` (5 or 20), and the duration histogram has buckets for 10 and 20 s.
- What this does not do: a file with a real gap still waits for the recovery of its record, and the 60-day limit of an upload
  is unchanged.
- Rollback: revert the change.
