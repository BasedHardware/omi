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
