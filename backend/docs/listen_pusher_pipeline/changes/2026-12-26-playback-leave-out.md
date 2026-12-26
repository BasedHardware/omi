# Playback saves near staging expiry

The sampler leader advances due saves with unheld staging files older than nine days. A full claim still
reserves 48 places for recordings published in the last day. The chart keeps saving off by default.

Use [the saver runbook](../../runbooks/batch-runtime-ramp.md#pull-playback-saves-on-spare-batch-cpu)
to mount the leave-out Secret before enabling `pull_listed`. Workerd checks each claim, page, hand-back and
settlement. [Refresh tests](../../../../backend-go/cmd/workerd/session_audio_list_test.go) cover a changed
list between claim and save and a damaged replacement.
