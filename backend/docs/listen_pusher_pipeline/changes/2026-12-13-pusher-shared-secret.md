# Trigger-stream shared secret: mount first, enforce later

SCA-8182. `backend-listen` sends `X-Pusher-Secret` on `/v1/trigger/listen` whenever
`PUSHER_SHARED_SECRET` is set. Pusher checks it there. Both charts now mount that key
from `<env>-omi-backend-secrets` with `optional: true`, so pods still start before the
Secret Manager key exists. On 2026-12-13 it did not exist in either project.

| `PUSHER_SHARED_SECRET_REQUIRED` | Secret unset | Header missing | Header wrong |
| --- | --- | --- | --- |
| off (default) | admit | admit | refuse 1008 |
| `true` | refuse 1008 | refuse 1008 | refuse 1008 |

With the flag off, a sender that predates the mount is still admitted, so pusher and listen
pods can pick up the key in any order during a rolling deploy or HPA scale-up.
`omi_pusher_trigger_auth_total{outcome}` counts every handshake.

The rollout order is:

1. Provision the Secret Manager key. This is a credential action for David.
2. Add the backend-secrets ExternalSecret mapping. It cannot land earlier, because
   `deploy-backend-secrets.sh` waits for the ExternalSecret to be Ready.
3. Roll both services.
4. Confirm 24 h with no outcome other than `verified`.
5. Set the flag on pusher only.

In dev, the Cloud Run `backend` also calls pusher and needs the secret before a dev flip.
The pushd chart (#28456) follows the same order.

`verify_pusher_config_references.py` now treats an optional `secretKeyRef` key as not
required. It still requires the Secret object, so a pusher deploy does not fail before the
key exists.
