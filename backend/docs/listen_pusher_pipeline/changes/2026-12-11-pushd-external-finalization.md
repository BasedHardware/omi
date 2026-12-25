# External finalization close notices

SCA-8611 implements the opcode 104 design approved on SCA-8182. Python owns
all live-capture finalization jobs. The external notice tells the pusher serving
the socket to close recording custody. It sends no result. For an unexpected
legacy request, pushd returns a byte-compatible 201 so the listener follows its
existing retry and recovery behavior. pushd discards credential contents and
counts only their presence in `omi_pushd_finalization_requests_total`.

For an external route, listen sends the notice after offering buffered relay
audio on the same socket. Python pusher commits its tail before marking the
record close. Switch and socket-end paths still close a recording if the notice
is lost or deferred. With close v2 enabled for an account its negotiated
protocol owns the close. Go custody will consume the opcode 104 close action
when C3 supports serving those sockets.

## Release order

1. Deploy P0 to all Python pusher replicas before setting
   `LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED=true` (P1). The default is off.
   Older Python peers interpret a platform-key notice as legacy inline work.
   The job ID and generation make it contend with backend-sync for one durable
   claim. BYOK notices carry neither keys nor claim coordinates.
2. Collect the F1 proposal before changing
   `LISTEN_FINALIZATION_DISPATCH_MODE` to `cloud_tasks`. Measure backend-sync
   instance count, CPU, and concurrency at its 24-hour weekday peak. Estimate
   added concurrency from peak finalizations per second times p95 finalization
   duration, and compare peak dispatch with `conversation-finalization` queue
   rate and concurrency limits. Record seven days of inline durable job
   success, failure, and stale shares and created-to-completed p50/p95 latency.
   Include the estimated backend-sync instance cost for the new load.
   Get David's decision with that evidence. After activation, read back at
   one hour and 24 hours. Stop if failure share increases by more than one
   percentage point or p50 latency increases by more than 60 seconds.
3. Roll out `LISTEN_LOCAL_BYOK_FINALIZATION_ENABLED=true` (F2). The default is
   off and the setting is latched per listen session. The listen-local
   finalizer admits key-bearing BYOK work. It stops admitting claims on SIGTERM
   and waits for up to 80 seconds from the signal. Interrupted work retains
   its lease, the recovery sweep re-fences it after expiry, and a key-bearing
   session can resume it. Check BYOK stale and dead-letter shares against the
   trailing seven days.
4. After the parent issue's custody, adapter parity, side-effect ownership and
   mirror gates are satisfied, the listen router can select `HOSTED_PUSHD_API_URL`
   using `LISTEN_PUSHD_ROUTE_MODE=serve` and an explicit
   `LISTEN_PUSHD_ROUTE_MODE_SERVE_PERCENT` or
   `LISTEN_PUSHD_ROUTE_MODE_SERVE_UID_SHA256S` cohort. The selector also
   requires P1, Cloud Tasks mode and the session's F2 latch. The URL stays
   latched across relay reconnects. The chart defaults to zero replicas and
   the listener defaults to zero pushd traffic. Watch for zero unexpected 104s
   during canary and over 24 hours at full traffic. Compare
   `record_seal_refused{reason}` per thousand recordings before and after P1.

For rollback, set the route mode to `off` for new sessions, wait until
`omi_pushd_active_ws_connections` reaches zero, then restore inline mode or
disable F2. To disable P1, turn its sender flag off. P0 can continue accepting
both forms.
