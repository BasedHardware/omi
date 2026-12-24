# Large held-audio downloads

SCA-10377 gives `GET /v2/sync-local-files/held-audio/{segment_id}/audio` at least
60 seconds to start its response. Preparing an 88 MB WAV can exceed the production
30-second GET timeout. The handler still completes the artifact read and privacy
checks before sending any bytes. Listing and committing keep their existing deadlines.

The change ships with the backend. Revert the commit to restore the GET default.
The [timeout tests](../../../tests/unit/test_timeout_middleware.py) cover route
selection and the [replay tests](../../../tests/unit/test_held_local_replay.py)
cover the WAV response and privacy refusals.
