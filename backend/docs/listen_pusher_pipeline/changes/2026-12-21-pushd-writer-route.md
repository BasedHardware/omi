# Change the writer cohort without restarting Listen

[SCA-8182 and PR #29440](https://github.com/BasedHardware/omi/pull/29440)
let Release return new sessions to Python without interrupting live sockets.
This replaces direct environment activation in the December 11 close notice plan.
Serving requires separate Release approval, including the
[app integration checks](../live-listen.md#pushd-realtime-app-integrations).

## Start a writer cohort

Keep `LISTEN_PUSHD_ROUTE_MODE=shadow` and `LISTEN_PUSHD_MIRROR_PERCENT=0`.
Zero disables only mirroring. Require Cloud Tasks, listen-local BYOK finalization,
external close notices and `PUSHER_SHARED_SECRET`. Never point the mirror at
the writer or enable direct serve in production.

When opening a pusher session, Listen reads `/var/run/omi-pushd/route` from
the optional `prod-omi-pushd-route` ConfigMap. Only `serve:N` (one to three
ASCII digits, 1–100) routes a stable percentage of users to `prod-omi-pushd-serve`.
Missing, unreadable, malformed or `off` routes keep new sessions on Python.
Legacy cohort settings have no effect on this route. Reconnects keep the original writer.

## Return to Python

Dispatch `pushd-python` to publish `off`. ConfigMap projection is asynchronous.
Confirm that new sessions reach Python on both active Listen slots and drain
existing writer sessions before teardown.

The [release checks](../../../../.github/scripts/test_pushd_release.py)
cover repeated stops, slot selection and drain evidence. Follow the
[writer runbook](../../../../backend-go/deploy/pushd/README.md) to verify
actual routing after projection and before teardown. The stop keeps source
admission and skips the Firestore index check because it only closes routing.
