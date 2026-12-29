# Playback checks across saver pods

The [playback saver](../audio-custody-and-playback.md#playback-saver-claims) marks sampled uploads
so another pod can verify the same generation after an interrupted save. It also checks reused prefixes
in capped runs. No rollout or flag change. See the [runbook](../../runbooks/batch-runtime-ramp.md#standalone-saver-deployment)
and [retry tests](../../../tests/unit/test_go_session_audio_worker.py).
