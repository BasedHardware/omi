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

## Desktop client settings

`ClientUnit` exposes the three authenticated voice routes and
`GET /v1/config/api-keys` in full mode. The optional client settings come
from `FIREBASE_API_KEY` and `GOOGLE_CALENDAR_API_KEY`. Only those two named
fields can be returned. The account preference is a fenced merge of
`assistant_voice_id`. The staged public feeds and model pick remain outside
this unit.

`TestVoiceProxyPython` in cmd/apidreplay checks the Python responses and
store changes, including retries, other owners, validation and deletion.
On authenticated requests without activity headers, the catalog and
settings cost one Firestore read each in Go versus three in Python.
Preference GET costs three versus four. A successful PATCH costs two
versus four, plus one merge in both. No SQL tables or provider calls are
involved. To refresh, unpack `cmd/apidreplay/testdata/voice-proxy.tar.gz`,
run the [recorder](../../../parity/port_goldens/README.md) with
`--unit voice-proxy --dir <directory>`, and repack the JSON files including
MANIFEST.json.

## Public desktop releases

The apid desktop unit also mounts GET /updates/latest and GET /download
in read-only and full modes. Neither uses the appcast cache. Each request
streams desktop_releases ordered by build_number descending, with descending
document ID on ties. Both implementations read one document per ordered
row, minimum one. No custom index, provider secret or SQL access is needed.
An inactive higher build drops out immediately, even when the live stable
version string sorts lower. Query parameters have no effect.

TestDesktopReleasesPython uses the same refresh procedure as the client
routes with desktop-releases.tar.gz. Record the first response to /download
so the destination never receives a request.
