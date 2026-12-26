# Voice proxy, Slice 1

The staged unit serves voice preferences and the legacy desktop feed. Its optional daily
model pick uses a separate port. See the [design](../../../docs/ports/voice-proxy/DESIGN.md).

| Contract | Test |
| --- | --- |
| V1–V4 require a tenant principal and the deletion gate. V5–V7 are public. V4 requires Approval A and a model port. Each route declares its effect. | `TestSliceOneRoutePoliciesAndMountGate` |
| Invalid PATCH JSON and a blank V4 uid stop before accessing a port. | `TestVoicePatchMalformedJSONAndBlankModelUID` |
| Draft fixtures use the seven Slice 1 rules and assert exact response bytes against the Python helpers. | `TestSliceOneDraftCases` in `voiceproxystore` |

## Local apid mount

Only the catalogue and owner preference GETs and the fenced preference PATCH
are in the voice-proxy inventory. Keep the desktop feed and model provider
separate. No synthesis request is made by these routes. For activity parity
use route mode with APID_READONLY_ACTIVITY=on and Redis. The catalogue needs
no business read, the preference GET reads one owner, and PATCH merges one
field under the deletion fence.

TestVoicePreferences in cmd/apidreplay checks the recorded Python responses,
activity, deletion refusals and changed documents. To refresh from backend,
run the port_goldens README command with unit voice-proxy and directory
../backend-go/cmd/apidreplay/testdata/voice-proxy.

## Voice inbox reads

The voice-inbox unit serves the public Markdown and the owner's Lead Agent
selection. TestVoiceInbox in cmd/apidreplay compares both with Python,
including unsupported, missing and other-owner keys. The lookup uses
CredentialMetadata filtered by owner and document ID. No key material is
returned. Keep switching on Python because it can move pending prompts.

Refresh guide.md from backend/utils/voice_inbox_guide.py by writing the
VOICE_INBOX_GUIDE string without an additional newline. Record unit voice-inbox
into ../backend-go/cmd/apidreplay/testdata/voice-inbox from backend.

The agent-inbox fixtures exercise MCP key admission, the shared read bucket,
key-specific delivery, last seen and account deletion. Regenerate with
`python -m parity.port_goldens record --unit agent-inbox --dir ../backend-go/cmd/apidreplay/testdata/agent-inbox`.
The three cold deletion fixtures retain Python's result in then. Their
expect_go entries require the same 403 and no writes. Report these separately.

The wait cases need scripts/with-redis.sh around the recorder and --jobs 1.
Seeded notices expire in 30 seconds. The replay compares the refreshed lease
and the complete stream, including the initial entry on idle polls. The
blocking pool is separate from admission Redis. Explicit 50-second waits
require a load balancer deadline that leaves time to recheck access.

The MCP scope fence runs after the account gate and before the shared
mcp:read bucket. TestReviewInboxServer in cmd/apid checks that a denied
scope leaves the counter unchanged. Keep legacy grant repairs and first-use
telemetry on Python pending integration with the key adapter.

Large agent-inbox and entity-pages seeds use the recorder's
given.firestore_packed format. For a reverse-order --check, copy the
cases to a temporary directory, expand the compact JSON with
parity.port_goldens.snapshot.canonical and regenerate the manifest there
with write_manifest. Keep the packed field intact. The Go replay expands
it before substituting the per-case owner.
