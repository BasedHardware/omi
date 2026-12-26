# Voice proxy adapters

| Contract | Test |
| --- | --- |
| Voice preference reads and merges are fenced on the authenticated uid. Missing preferences use Charon. | `TestVoicePreferencesRespectBothDeletionFences`, `TestSliceOneDraftCases` |
| Failure to read the deletion marker or voice store refuses the request. | `TestVoiceStoreAndGateFailuresRefuse` |
| The legacy feed shares one refresh across routes. Channel changes become visible after the snapshot expires. | `TestReleaseSnapshotSharesReadsAndRefreshesPublishedChannels` |
| Failed refreshes serve the last complete snapshot. Without one, each route returns its Python error. | `TestReleaseOutageWireAndLastKnownGood` |
| Concurrent model requests share one fetch. A warm failure preserves the pick and timestamps. | `TestDailyModelPickSingleFlightAndStaleRecovery` |
| Draft wire vectors run through the mounted HTTP shell on Firestore and Redis, with Artificial Analysis on loopback. | `TestSliceOneDraftCases` |

TestAutoModel in cmd/apidreplay exercises the staged model picker only on a
loopback HTTP server. Python and Go use a synthetic key. Compare the method,
path, body digest, required key header, call count and response. Record unit
auto-model into ../backend-go/cmd/apidreplay/testdata/auto-model from backend.
An expired success survives a failed refresh, which retries after 60 seconds.
A cold fallback gets its own daily timestamp. The route remains outside apid
pending the key grant described in the voice-proxy design.
