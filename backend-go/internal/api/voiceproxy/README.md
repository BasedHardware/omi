# Voice proxy, Slice 1

The staged unit serves voice preferences and the legacy desktop feed. Its optional daily
model pick uses a separate port. See the [design](../../../docs/ports/voice-proxy/DESIGN.md).

| Contract | Test |
| --- | --- |
| V1–V4 require a tenant principal and the deletion gate. V5–V7 are public. V4 requires Approval A and a model port. Each route declares its effect. | `TestSliceOneRoutePoliciesAndMountGate` |
| Invalid PATCH JSON and a blank V4 uid stop before accessing a port. | `TestVoicePatchMalformedJSONAndBlankModelUID` |
| Draft fixtures use the seven Slice 1 rules and assert exact response bytes against the Python helpers. | `TestSliceOneDraftCases` in `voiceproxystore` |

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
