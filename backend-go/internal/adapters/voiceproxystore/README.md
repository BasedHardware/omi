# Voice proxy adapters

| Contract | Test |
| --- | --- |
| Voice preference reads and merges are fenced on the authenticated uid. Missing preferences use Charon. | `TestVoicePreferencesRespectBothDeletionFences`, `TestSliceOneDraftCases` |
| Failure to read the deletion marker or voice store refuses the request. | `TestVoiceStoreAndGateFailuresRefuse` |
| The legacy feed shares one refresh across routes. Channel changes become visible after the snapshot expires. | `TestReleaseSnapshotSharesReadsAndRefreshesPublishedChannels` |
| Failed refreshes serve the last complete snapshot. Without one, each route returns its Python error. | `TestReleaseOutageWireAndLastKnownGood` |
| Concurrent model requests share one fetch. A warm failure preserves the pick and timestamps. | `TestDailyModelPickSingleFlightAndStaleRecovery` |
| Draft wire vectors run through the mounted HTTP shell on Firestore and Redis, with Artificial Analysis on loopback. | `TestSliceOneDraftCases` |
| Lead agent selection uses an owner-filtered credential lookup after reading the user pointer. Unsupported app keys are distinguished from manually named keys. | `TestVoiceInbox` in cmd/apidreplay |
| Hosted choices use the newest live receiver. The switch is checked on each request and leaves hosted status visible when off. | `TestVoiceInbox` in cmd/apidreplay, `TestLeadAgentSwitchIsReadPerRequest` |
