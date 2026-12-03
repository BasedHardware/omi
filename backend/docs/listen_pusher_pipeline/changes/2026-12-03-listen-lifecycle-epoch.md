# Listen lifecycle: cached row, Redis epoch hint, confirm before acting (SCA-6366)

## What changed

`LiveConversationController.lifecycle_loop` re-read the whole current conversation every 5 s
(`listen_lifecycle_poll`, 23.4M reads/day at 2026-12-02T23:45:45Z) only to notice changes made
elsewhere: the row deleted, `status` leaving `in_progress`, the producer token taken over, a closed flag
or the calendar window.

`LISTEN_LIFECYCLE_EPOCH` (`off|shadow|on`; unset or unknown is `off`) now selects how it learns:

- **Writers** that can change a live row wrap their commit in
  `database.conversation_epoch.bump_conversation_epoch`: a pre-bump (this commit's token added to a pending set
  with `PX 60000`, counter +1) before the transaction runner and a post-bump in `finally` (counter +1, only
  its own token removed, so overlapping writers never release each other's pending mark). The bump never
  runs inside a retried transaction function and never fails the write. Writers bump unless the mode is `off`.
- **The socket** does one pipelined round trip (`GET` of `listen:conv_epoch:{uid}:{cid}`, `"{nonce}:{counter}"`,
  TTL 1 h, and `SCARD` of the pending set `listen:conv_epoch_pending:{uid}:{cid}`) per iteration, before any Firestore read, and re-reads when the
  value differs (new nonce, lower or higher counter), the key is missing (recreated with `SET NX` and a fresh
  nonce), a writer is pending, Redis errors, or 30 s have passed since the last read. At bind it always reads.
- **Pod probe:** each listen pod writes `listen:epoch_probe:{pod}` every 5 s. A failure (for example
  maxmemory refusing writes while reads succeed) puts every socket on that pod back on the 5 s poll for 60 s.
- **Confirm before act (`on`):** when the cached row picks rollover, finalize, rotate or a 1013 close, one fresh
  read runs the existing decision first. A renew refusal on a cached row is confirmed the same way, so a row
  finalized elsewhere rolls over instead of closing 1013.
- **Shadow:** the 5 s poll stays authoritative and unchanged. The serve decision runs beside it and counts
  `omi_listen_epoch_shadow_total{outcome,field}`, `omi_listen_epoch_detect_delay_seconds{via}` and
  `omi_listen_epoch_reread_total{mode,reason}`. Writers report `omi_listen_epoch_bump_total{writer,phase,outcome}`
  and `omi_listen_epoch_commit_seconds{writer}`.

Takeover fencing is unchanged: `claim`, `renew` and `disconnect` stay transactional and token-fenced. The epoch
only decides when the socket reads; it never gates a write.

## Detection bound

5 s whenever a bump lands. When both bumps are lost (or the commit outlives the pending TTL and the post-bump is
lost), up to the 30 s fallback, accepted by David on 2026-12-03 00:48Z.

## Read sites

`listen_lifecycle_poll` (off, shadow, degraded pod), `listen_lifecycle_epoch_reread`,
`listen_lifecycle_fallback`, `listen_lifecycle_confirm`.

## Writer inventory

`backend/scripts/check_listen_epoch_writers.py` (checks manifest `listen-epoch-writer-inventory`) fails on any
unclassified function that writes `status`, a closed flag or `listen_batch_producer`, or deletes a conversation,
and on any bump entry whose owner does not call the helper.

## Rollout

Declared `on` on backend, backend-sync, backend-sync-backfill, backend-integration, backend-listen and
pusher (on at merge behind the kill switch, Firestore owner 2026-12-03). Unset or unknown stays `off`.
In `on`, `omi_listen_epoch_shadow_total{outcome,field}` counts each row change a full read found by its
trigger: `signalled` from a bump; `fallback_only`, `redis_error`, `key_missing`, `nonce_reset`, `degraded`
or `missed` (a confirm) when no bump announced it. Kill switch: `shadow` (restores the authoritative 5 s
poll and the shadow comparison) or `off`.
