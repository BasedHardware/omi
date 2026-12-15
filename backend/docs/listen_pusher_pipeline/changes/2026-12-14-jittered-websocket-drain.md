# Rolls close Listen and Pusher sockets one at a time

Until now a rolling update closed every socket on a Listen or Pusher pod at SIGTERM. Every client on the pod
reconnected in the same second, and the Listen canary could wait without limit for the old slot to reach zero
sockets.

- **Drain.** The preStop hook calls `POST /__internal/drain?wait=true`. Readiness flips first. After 20 s for NEG
  deregistration, each socket closes with `1012` at its own random offset inside a 240 s window on Listen and a
  180 s window on Pusher. Contract: [rolling-update socket drain](../live-listen.md#rolling-update-socket-drain).
- **Charts.** Both use `maxUnavailable: 0`, `maxSurge: 4` and a 360 s grace. Pusher's `drainingTimeoutSec` goes from
  60 to 240.
- **Listen canary.** One 10% stage with a 10-minute bake, then 100% of new sockets, then a 5-minute final watch.
  After that the adapter scales the old slot to zero and lets each pod's preStop drain its sockets, waiting at most
  420 s. This needs the slot's backend service to keep a removed endpoint for at least 300 s. Below that, the adapter
  keeps the old passive zero-socket wait.
- **Rollback.** Set `LISTEN_DRAIN_JITTER_SECONDS=0` or `PUSHER_DRAIN_JITTER_SECONDS=0` to restore the legacy close at
  SIGTERM. The value is read by pods that start after the change. To undo the charts and the stages, revert the PR.
- **Prerequisite.** Read 2026-12-14: the live Listen backend service has `drainingTimeoutSec: 0`. Until a prod operator
  raises it to 300, the LB cuts Listen sockets when a pod leaves the NEG, just as it does today. The canary keeps its
  passive wait.
