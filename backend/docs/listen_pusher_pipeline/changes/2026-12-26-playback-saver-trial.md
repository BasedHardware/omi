# Settings for one trial of the playback saver

`prod_audio_saver_trial_values.yaml` renders the saver as a Job with one pod. It stops at $2 of list price, Kubernetes ends
it after four hours, and nothing restarts it. No install uses the file: the [runbook](../../runbooks/batch-runtime-ramp.md)
renders only the saver's template and creates it by hand.

Playback saving stays off in production (`GO_BATCH_SAVE_SESSION_AUDIO=off`). For the trial the running `workerd` is switched
to `pull`, which only lets the saver claim recordings, and back to `off` at the end. Recordings the trial doesn't reach stay
owed with their staged files.

[Render tests](../../../tests/unit/test_go_session_audio_deploy.py) cover the limits and that the trial applies nothing of
the GPU workers. The trial has not run yet.
