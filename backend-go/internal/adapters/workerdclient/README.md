# Workerd v1 GPU adapter

The dev command accepts a single finite window from the session-backed
[workerd handler](../../../cmd/workerd/batch_compute_http.go). Only the
session-staging namespace and canonical 16 kHz mono PCM16 WAV are supported.
The server must include the non-consuming recheck route from #28310. The
empty-list probe requires its authenticated v1 validation error before pull.

The CLI requires an explicitly provisioned dev environment with ADC for the
accepted service identity and the staging bucket, the existing Go encryption
secret, and these settings. Never use a production endpoint or bucket.

- Set `ENVIRONMENT=dev`, `GPUFEED_DEV_ORIGIN` (HTTPS origin only) and
  `GPUFEED_DEV_AUDIENCE` (the service's accepted OIDC audience).
- Set `GPUFEED_DEV_BUCKET` and `GPUFEED_DEV_NAMESPACE` to match the staged objects.
- After [offline qualification](../../gpufeed/README.md#dev-l4-qualification),
  replace the language and WAV arguments with `--workerd` for one **mutating**
  dev smoke window. Use only approved dev fixtures. A session can yield several
  units with one owner and hence only one active slot. This smoke run does
  not measure saturated throughput.

| Contract | Evidence |
| --- | --- |
| Never probe with a real lease. Stop on missing or unauthorized recheck. | `TestRequireRecheckBeforeSpending` |
| Renew before reading, then every third of the remaining lease or 15 seconds. On cancellation or expiry stop work and discard late results. | `TestHeartbeatLossCancels` |
| Use one initial grant at dispatch. Retry 5xx only for renewals, non-consuming checks and identical completion receipts with bounded backoff. | `TestGrantRecheckAndPublish` |
| Refused, contradictory and missing grants fail closed. Check before sending PCM, at each ASR callback and on both sides of staging. | `TestRefusalAndRevocation` |
| Release unused reservations. Only explicit worker failures may fail the attempt. Let workerd resolve ambiguous grants and disconnects. | `TestDeferFailRelease` |
| Pin bucket, owner, chunk, generation and plaintext binding. Encrypt results under a fresh create-only name before fenced settlement. | `TestSessionObjectBinding` |

A lost completion can leave an encrypted uncommitted object in the existing
staging lifecycle. This adapter never deletes objects or retries a paid grant.
