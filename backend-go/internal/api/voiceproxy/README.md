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
user's lead agent. Only `lead_agent_key_id` appears in the JSON, including
an explicit null for an absent, unsupported or unowned selection. Neither GET
has paging or filter parameters. The guide skips authentication and storage.

Run `TestVoiceInbox` in cmd/apidreplay with Firestore and Redis. It uses
the activity hook for the authenticated read. Refresh the archive with the
[recording commands](../memories/README.md#refresh-the-python-comparisons)
using `unit=voice-inbox` and `-run '^TestVoiceInbox$'`. The archive includes
all request inputs. The recorder identifies the last commit touching its
listed Python sources.

Leave agent delivery on Python until its deletion cases match without
alternate expectations. Chat ratings also need a lower read count before
the chat-data unit can move together.

The emulator recorded zero reads for the guide. Lead-agent reads, including
admission, were 3 Go / 4 Python without a pointer, 4 / 5 with a pointer,
8 / 8 with desktop activity, 1 / 1 for deletion and 0 / 0 for auth errors.
The invalid-token input disables local development so Python uses the
regular rejection path. Rollout requires user, marker and MCP key reads,
the user_id index on mcp_api_keys and the read-only activity writer with
its Redis throttle. Neither handler uses Postgres.
