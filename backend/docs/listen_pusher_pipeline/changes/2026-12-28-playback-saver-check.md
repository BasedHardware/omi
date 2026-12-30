# Playback saver first run

The [saver](../audio-custody-and-playback.md#playback-saver-claims) can stop after a set number of new files
and check sampled generations through the playback decoder. The [first Deployment](../../runbooks/batch-runtime-ramp.md#standalone-saver-deployment)
checks every new file before the wider run. The chart stays off by default.
See `test_go_session_audio_worker.py` and `test_go_session_audio_deploy.py` for the worker and manifest checks.
