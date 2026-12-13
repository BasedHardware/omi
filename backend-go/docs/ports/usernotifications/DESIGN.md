# Device delivery

The [registration design](../user-notifications/DESIGN.md) owns token storage.
The optional sender has no route or worker binding.

## Implicit state

The configured Firebase project and OAuth source select the sender. One call
addresses one token. The response contains a provider receipt or a stale-token
flag. No delivery code reads or mutates registration documents.

## Crash and race table

| Interruption | Recovery |
| --- | --- |
| The HTTP response is lost | Delivery is unknown. The adapter never retries automatically. |
| A registration changes during a send | The caller must match the rejected token before cleanup. |
| FCM rejects a payload or throttles a project | The caller gets an error and retains the token. |
