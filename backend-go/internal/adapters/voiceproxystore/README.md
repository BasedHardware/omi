# Voice preferences and desktop downloads

* `TestVoicePreferencesRespectBothDeletionFences` and `TestVoiceStoreAndGateFailuresRefuse` check the authenticated owner and the deletion marker in the transaction.
* `TestReleaseRollbackIsImmediate` and `TestReleaseOutageAfterSuccessfulRead` check that each request reads current publication state. A withdrawn build must disappear even inside the previous cache lifetime.
* `TestReleaseBuildValidation` and `TestReleaseBytesAndCanceledRefresh` cover Firestore value conversion and cancellation.

TestAutoModel in cmd/apidreplay exercises the staged model picker only on a
loopback HTTP server. Python and Go use a synthetic key. Compare the method,
path, body digest, required key header, call count and response. Record unit
auto-model into ../backend-go/cmd/apidreplay/testdata/auto-model from backend.
An expired success survives a failed refresh, which retries after 60 seconds.
A cold fallback gets its own daily timestamp. The route remains outside apid
pending the key grant described in the voice-proxy design.
