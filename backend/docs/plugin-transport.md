# Plugin Transport v2

Plugin Transport authenticates Omi calls to operator-registered HTTPS services.
An app absent from the registry keeps its existing routing. An invalid
registration or signer configuration refuses signed operations for that app.
Authenticated app detail and OAuth responses put short-lived launch grants in
private copies of the setup, home and completion URLs. Owner edits strip those
grants before storing metadata.

## Configuration

| Variable | Where it belongs | Format |
| --- | --- | --- |
| `OMI_PLUGIN_TRANSPORT_JSON` | Backend issuers | JSON object keyed by app ID. Each value has an HTTPS `base_url`, optional `health_path` (default `/health`) and optional `capabilities` (default `[]`). |
| `OMI_PLUGIN_SIGNER_JSON` | Backend issuers only | `{"kid":"k2","seed":"<base64url Ed25519 seed>"}`. The seed decodes to 32 raw bytes. |
| `OMI_PLUGIN_VERIFY_KEYS` | Backend issuers and every verifier | JSON object mapping `kid` to base64url-encoded 32-byte raw Ed25519 public keys for that environment. Manage the integrity of this configuration as part of the deployment. |
| `OMI_PLUGIN_APP_ID` | Standalone verifiers and pCloud | Registered app ID. The shared Zapier service can use `OMI_ZAPIER_APP_ID` and refuses conflicting values when both are set. |
| `OMI_PLUGIN_COOKIE_SECRET` | The ten standalone OAuth plugins | Base64url-encoded 32 random bytes. Use a distinct stable secret per service and share it across that service's replicas. |
| `OMI_PLUGIN_REPLAY_REDIS_URL` or `OMI_PLUGIN_REPLAY_DB_PATH` | The ten standalone OAuth plugins | Set one. Use shared Redis for replicas or an absolute SQLite path on a persistent volume for a single instance. |

The registry accepts only `backup_audio`, `zapier_connection` and `voice_origin`
as privileged capabilities. For example:

```json
{
  "<pcloud-id>": {"base_url":"https://pcloud.example","capabilities":["backup_audio"]},
  "<zapier-id>": {"base_url":"https://plugins.example","health_path":"/zapier/health","capabilities":["zapier_connection"]},
  "<ordinary-id>": {"base_url":"https://tools.example","capabilities":[]}
}
```

The signer validates that the active seed derives the registered public key for
its `kid` when loading configuration. The registry rejects legacy `key` fields,
duplicate JSON keys, unknown or repeated capabilities, and malformed origins or
paths. A registered endpoint must match its trusted HTTPS origin and path
prefix. Sign-in steps and the app home page may link to another HTTPS host, such
as Zapier's own site. The backend returns those links as stored, without
a grant. Clients still append the plain `uid` parameter to setup links, as they
do for unregistered apps. Status
probes and deliveries never leave the registered origin. Server HTTP requests resolve public addresses once, retain the
original Host and TLS SNI, and disable redirects. Registered webhook recovery
probes the configured health endpoint with GET.

## Signed requests

JWTs use `alg=EdDSA`, `typ=JWT`, and a configured `kid`. Claims include issuer
`omi-plugin-transport/v2`, an exact scalar `aud` app ID, nonempty `sub`, exact
`scope`, integer `iat` and `exp`, and a random `jti`. Verifiers allow up to
15 seconds of clock skew.

| Scope | Maximum lifetime | Binding |
| --- | --- | --- |
| `setup` | 10 minutes | Account and intended launch URL. Consumed when a session starts or a Zapier setup mutation commits. |
| `status` | 10 minutes | Account and intended status URL. Reusable for polling. |
| `delivery` | 60 seconds | Account, method, encoded path, ordered query, body digest and `X-Omi-Idempotency-Key` value or its absence. |
| `audio` | 7 days | Account, app ID and exact `conversation_id`. |

The backend constructs the logical URL before DNS pinning. The `path` claim
contains the encoded HTTP path. `query_sha256` hashes canonical JSON of ordered,
decoded `[name, value]` pairs. It keeps blank values and repeated-value order.
For launch and status only, the hash excludes `uid` and `omi_token`. The
verifier requires one of each, and `uid` must equal the JWT subject.
Delivery covers the entire query. Duplicate reserved parameters, delivery
signature headers, and idempotency headers are rejected.

Deliveries carry the JWT in `X-Omi-Plugin-Authorization`. The signer issues it
just before sending, after semaphore and DNS waits. Canonical JSON uses sorted
keys, compact separators, ASCII escaping and finite numbers. Raw-audio calls
hash the exact bytes. Signed GET tools merge endpoint parameters and tool
arguments before pinning, hash an empty body and send the completed URL.

A verifier checks the signature, request and account before atomically
consuming a setup or delivery nonce. The nonce identity covers issuer, app,
scope and `jti` through expiry plus skew. Redis uses `SET NX EX`. Standalone
single-instance deployments can use a unique SQLite insert. pCloud uses its
existing transactional store and Zapier uses its existing Redis. An
unavailable store rejects new side effects. Status polling and reloads with a
valid same-account session do not consume nonces. Fresh backend attempts
receive fresh `jti` values. Business handlers still own deduplication across
attempts, including pCloud's durable per-conversation acknowledgment.

## Privileged routes

Finalized fanout mints `_omi_backup_audio_token` only in the private payload
for each app with `backup_audio`, then signs the payload. Both `HEAD` and
`GET /v1/apps/{app_id}/backup-audio/{conversation_id}` recheck the current
capability, account-deletion state, app availability, enabled state, ownership
and conversation eligibility. HEAD is metadata-only. GET uses the canonical
saved-audio playback manifest. pCloud uses HEAD to recheck access before
provider writes, including transcript-only jobs. It only fetches the audio
manifest when the account enabled audio backup.

A chat turn carries the stored ID of the message that started it. Chat tools of
an app with `voice_origin` receive it in the signed payload (the query for GET
tools) under exactly one field: `_omi_voice_message_id` when a voice message
started the turn, `_omi_typed_message_id` when the user typed it in Ask Omi.
Re-entries, messaging-channel turns and stateless reply generation carry
neither. The backend drops any value the model supplied under either name.
Other apps and MCP tools never receive them.

A `voice_origin` tool response that is a JSON object may include
`"omi_turn_handled": true`, but only when the app holds a receipt (routed or
accepted and pending) for that exact message ID. The backend honors it only on a
call that carried one of the two IDs. For the rest of that turn, every phone
device tool (`search_contacts`, `propose_message`, `request_permission`)
returns this result without reaching the phone:

```json
{"ok": false, "reason": "handled_by_app", "app_id": "<app id>", "error": "..."}
```

The model sees the app's `result` (else `message`) and a note to answer from
the receipt. The state lives in one turn, so other turns of the same or other
accounts are unaffected. A `voice_origin` app's tool descriptions also tell the
model to call them before those device tools when the request may be the app's.
Accounts without such an app see no prompt or tool change.

The Zapier setup page validates its launch URL and binds its forms to the
grant with a secure, host-only CSRF cookie. Connect exchanges the grant with
the fixed backend origin at `POST /v1/apps/{app_id}/zapier-connection`. The
backend requires current app availability and `zapier_connection`, checks the
grant against the app's setup URL, and consumes the nonce in Redis before
returning a `Cache-Control: no-store` JSON response with a `token` field. This
preserves setup before the user enables the app in Omi. The page does not
consume the nonce again on connect, because both services share that Redis.
Disconnect calls no backend and consumes the nonce itself.

Zapier checks the returned `oz2.<base64url-uid>.<base64url-32-random-bytes>` UID
against the launch subject and atomically records the SHA-256 token digest and
enabled state. The application uses `authData.token` as the bearer. Each call
checks the enabled slot and digest in constant time, including any supplied
UID hint. Replacement or disconnect revokes the previous token. A failed
exchange preserves the prior slot. The backend accepts only signed grants on
its plugin endpoints.

The Notion CRM setup page and status route on the same service take only links
signed for the app `notion-crm`, a constant in `plugins/oauth/notion_setup_auth.py`;
there is no unsigned mode. The page ties its
OAuth state to a host-only cookie, so the redirect URI configured in Notion must
use the host of the registered setup link. A setup grant saves one connection, and
everything started from it ends 30 minutes after the link was issued. An unproven
status request always gets `{"is_setup_completed": true}`, whatever the account,
because installed apps show any other answer as a broken connection. The exception
is an unexpired proof signed with a key the service lacks: it gets 503, so the
backend does not enable the app while the keys are out of step. Follow the
[rollout and rollback order](#notion-crm-setup-check-rollout-and-rollback).

`OMI_ZAPIER_AUTH_MODE=transition` preserves the legacy Zapier API path for enabled
accounts without a v2 connection record and counts each fallback with
`zapier_unsigned_request_count=1`. A supplied malformed, mismatched or revoked
`oz2` credential always fails. After migrating existing connections, set the
mode to `enforce`. Setup, status and backend delivery require v2 grants in
both modes.

## Deployment and rotation

| Service | Release boundary |
| --- | --- |
| Backend issuers | Configure each runtime that serves app detail, enable or OAuth, chat tools, realtime delivery or finalized conversation fanout. Use the same registry, active signing key and public keyring in the environment. |
| Shared Zapier service | The Cloud Run `plugins` workflow builds `plugins/Dockerfile` and serves the root `main:app`, which includes Zapier. Configure the public keyring, app ID and existing Redis on that shared service. Set `OMI_BASE_API_URL` to the intended HTTPS backend origin. |
| Zapier JS integration | Authentication, actions and triggers point to the Cloud Run `plugins` service. The former Modal host is gone. Merging or deploying does not change what Zapier runs: a new integration version has to be published in Zapier's developer platform. |
| Ten standalone OAuth apps | Deploy each from its own root under `plugins/`: Twitter Chat Tools, Slack, Google Calendar, Notion, Dropbox, Linear, Whoop, Hive, ClickUp and GitHub. Each carries byte-identical verifier and wire modules. Verify its health probe, persistent replay store and stable cookie secret. Slack, ClickUp and GitHub retain their post-OAuth session ownership. GitHub binds only its settings pages, OAuth and setup status; its `/tools/*` routes keep the `GITHUB_TOOLS_SECRET` guard. |
| pCloud | Deploy from `plugins/omi-pcloud-app` with the public keyring, existing volume and existing session and encryption configuration. Preserve job state and verify the worker at startup. |

Coordinate a clean v1-to-v2 cutover for already registered apps. Stage the
revisions and configuration in the environment, confirm the issuer/verifier
pairs, and switch affected traffic together. Drain pCloud jobs authorized by
v1 before switching and preserve persisted jobs and their encryption keys.
Users may need to reopen standalone settings once when the service switches
to its new cookie secret. Reopening uses a fresh app detail response.
Keep Zapier in transition during migration of legacy connections and use
its fallback counter to track the remaining traffic. Keep credentials,
query strings containing grants, and private payloads out of access logs.

For subsequent v2 rotation, publish the new public key alongside the old one
on every verifier first. Switch all issuers to the new seed and `kid` and
confirm when the last old-key issuer stopped. Retain the old public key for
at least seven days plus 15 seconds from that point so queued audio grants
can finish. Rotate verifier keyrings independently of plugin-local browser
secrets and pCloud encryption keys. Zapier's opaque connections continue to
work after the previous transport key is retired.

See [pCloud deployment and persistence](../../plugins/omi-pcloud-app/README.md).

### Notion CRM setup check: rollout and rollback

Do each check on every plugins revision that serves traffic. The simplest way is
to keep one revision at 100%.

1. **Keys.** Confirm that `OMI_PLUGIN_VERIFY_KEYS` holds the backend's signing key,
   by `kid` and key value. A revision that verifies deliveries must do so for
   exactly `notion-crm`; if it reads `OMI_NOTION_CRM_APP_ID`, set that value first.
2. **Registration.** Register the app and roll one issuer. Send one signed delivery
   through it for a connected test account: the row must appear in Notion. A
   revision that verifies deliveries must also not log it as unsigned. Then roll
   the other issuers and confirm that the setup and status links in app details
   carry `omi_token`. Wait for the old issuer instances to stop: the new status
   route would answer `true` to their unsigned install check.
3. **Candidate at 0%.** Give it a temporary tag. Signatures do not cover the host, so
   open fresh links from app details on the tag URL. Status must be `false` for an
   account that is not connected and `true` for a connected one, and the setup
   page must open. `true` for both means that the proof was not accepted. If the
   candidate verifies deliveries, also sign one in a backend runtime for an account
   that is not connected and post it to the tag URL within 60 seconds: 200 means
   accepted, and nothing is saved.
4. **Cutover.** Move 100% of traffic in one step, never a split: setup and callback
   must reach the same version. Remove every tag from older revisions, because
   their tag URLs still accept unsigned setup. An old callback already running
   can still save, so wait out the service's request timeout. The two versions
   keep their OAuth states under different Redis prefixes, so neither accepts the
   other's; a person caught in between starts again from the Omi app.
5. **After the drain.** On the service URL, repeat the status checks, confirm that setup
   without a proof gets 401, finish one setup and send one signed delivery.
6. **Enforcing signed deliveries** comes last: when every serving revision verifies them
   and the unsigned counter has stayed at zero.

To roll back, keep the registration, the app ID and the verification keys in
place, and restore a revision that has these setup checks. If there is none,
close setup before restoring an older one: leave `NOTION_OAUTH_CLIENT_SECRET` out
of the plugins revision. Notion then refuses every new connection, while saves
continue with the stored keys. An older revision also tells any caller whether an
account is connected, so return to a checked one soon. After a rollback, repeat
the signed delivery and status checks on every serving revision.

Never remove the registration while any serving revision has the setup check or
refuses unsigned deliveries: the backend's unsigned status probe would always hear
`true`, and refused saves are lost. Keep a verification key until no issuer signs with
it and the links and delivery retries it signed have expired.
