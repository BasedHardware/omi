# Pending audio survives a failed detail read

The [pending audio card](../conversations-v3.md#recording-derived-conversations-v3) now returns 503
on a failed lookup. The phone removes a processing row on 404, so that response requires a successful
lookup. Home can still list stored rows during a failure. The existing `pending_audio_card` rule and
read deadlines are unchanged.

The pending-unit query uses `FIRESTORE_NO_RETRY` so the Firestore stream preserves its original
exception for the warning traceback. The route test in `test_reliability_experiment_pending_audio_card.py`
injects a stream deadline and then an empty result to verify both responses.
