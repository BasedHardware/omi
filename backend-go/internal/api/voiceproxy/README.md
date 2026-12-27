# Voice proxy, Slice 1

The staged unit serves voice preferences and the legacy desktop feed. Its optional daily
model pick uses a separate port. See the [design](../../../docs/ports/voice-proxy/DESIGN.md).

| Contract | Test |
| --- | --- |
| V1–V4 require a tenant principal and the deletion gate. V5–V7 are public. V4 requires Approval A and a model port. Each route declares its effect. | `TestSliceOneRoutePoliciesAndMountGate` |
| Invalid PATCH JSON and a blank V4 uid stop before accessing a port. | `TestVoicePatchMalformedJSONAndBlankModelUID` |
| Draft fixtures use the seven Slice 1 rules and assert exact response bytes against the Python helpers. | `TestSliceOneDraftCases` in `voiceproxystore` |

## Voice inbox reads

The separate `voice-inbox` unit serves the public Markdown guide and the current
user's lead agent. The response lists ChatGPT and Claude in order in
`hosted_agents`, including readiness and the last delivery time and error.
An active Claude routine is ready. A ChatGPT subscription must be unexpired
and have a grant that still exists and has not been revoked. The newest
live receiver supplies delivery state, falling back to the newest unended
receiver. Receiver addresses, secrets and grant IDs stay private.

`lead_agent_key_id` names a ready hosted choice or an owned, supported
personal key. It is null for any other selection. When
`BUTTON_TO_AGENT_ENABLED` is 0, false, off or no, the handler skips the
pointer and key reads and returns a null choice. It still lists both
agents. The guide skips authentication and storage.

Run `TestVoiceInbox` in cmd/apidreplay with Firestore and Redis. It uses
the activity hook for the authenticated read. Refresh the archive with the
[recording commands](../memories/README.md#refresh-the-python-comparisons)
using `unit=voice-inbox` and `-run '^TestVoiceInbox$'`. The archive includes
all request inputs. The recorder identifies the last commit touching its
listed Python sources.

Leave agent delivery on Python until its deletion cases match without
alternate expectations. Chat ratings also need a lower read count before
the chat-data unit can move together.

Each authenticated request reads the owner's button receivers once.
It checks one grant per unexpired ChatGPT candidate until the first live
one, then reads the enabled pointer and a personal credential only when
needed. Replay enforces the Python read ceiling per request, including
admission. Rollout requires user, marker, button_agents, mcp_oauth_grants
and MCP key reads, the user_id index on mcp_api_keys and the read-only
activity writer with its Redis throttle. Neither handler uses Postgres.
